"""Tests for VeriPay database models, repositories, and Alembic migrations."""

from __future__ import annotations

import os
import pathlib
import sqlite3
import subprocess
import sys

import pytest
from sqlalchemy import event, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.base import Base
from app.db.models import (
    AuditEvent,
    DecisionRun,
    DocumentPage,
    Extraction,
    FieldEvidence,
    Invoice,
    InvoiceLine,
    PipelineJob,
    POCandidate,
    PolicyVersion,
    POLine,
    POReservation,
    PurchaseOrder,
    ReviewAction,
    ValidationResult,
    Vendor,
    VendorAlias,
)
from app.db.repositories import ExtractionRepository
from app.db.session import _configure_sqlite_connection

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]

EXPECTED_TABLES: set[str] = {
    "vendors",
    "vendor_aliases",
    "purchase_orders",
    "po_lines",
    "invoices",
    "extractions",
    "field_evidence",
    "invoice_lines",
    "po_candidates",
    "po_reservations",
    "decision_runs",
    "validation_results",
    "review_actions",
    "audit_events",
    "policy_versions",
    "pipeline_jobs",
    "document_pages",
}


def test_all_models_importable() -> None:
    """All SQLAlchemy model classes must be importable from app.db.models."""
    model_classes = [
        Vendor,
        VendorAlias,
        PurchaseOrder,
        POLine,
        Invoice,
        Extraction,
        FieldEvidence,
        InvoiceLine,
        POCandidate,
        POReservation,
        DecisionRun,
        ValidationResult,
        ReviewAction,
        AuditEvent,
        PolicyVersion,
        PipelineJob,
        DocumentPage,
    ]
    assert len(model_classes) == 17
    assert {cls.__tablename__ for cls in model_classes} == EXPECTED_TABLES
    for cls in model_classes:
        assert repr(cls())  # __repr__ works cleanly on every model


def test_metadata_contains_all_expected_tables() -> None:
    """Base.metadata.tables must contain all expected tables."""
    assert set(Base.metadata.tables.keys()) == EXPECTED_TABLES


def test_vendors_table_expected_columns() -> None:
    """The vendors table must expose all required columns from Spec s8.1."""
    vendors_table = Base.metadata.tables["vendors"]
    expected_cols = {
        "vendor_id",
        "legal_name",
        "tax_id",
        "status",
        "allowed_currencies",
        "payment_terms",
        "bank_account_hash",
    }
    assert set(vendors_table.columns.keys()) == expected_cols
    assert vendors_table.c.vendor_id.primary_key is True
    assert vendors_table.c.legal_name.nullable is False
    assert vendors_table.c.tax_id.nullable is True
    assert vendors_table.c.status.nullable is False
    assert vendors_table.c.allowed_currencies.nullable is False
    assert vendors_table.c.payment_terms.nullable is True
    assert vendors_table.c.bank_account_hash.nullable is True


def test_invoices_file_sha256_indexed_and_not_unique() -> None:
    """invoices.file_sha256 must be indexed and must NOT have a unique constraint."""
    invoices_table = Base.metadata.tables["invoices"]
    sha_col = invoices_table.c.file_sha256
    assert sha_col.index is True
    assert not sha_col.unique

    sha_indexes = [
        idx
        for idx in invoices_table.indexes
        if [c.name for c in idx.columns] == ["file_sha256"]
    ]
    assert len(sha_indexes) == 1
    assert sha_indexes[0].unique is False

    # current_extraction_id intentionally has no FK to avoid circularity with extractions
    assert len(invoices_table.c.current_extraction_id.foreign_keys) == 0


def test_vendor_aliases_and_audit_events_constraints() -> None:
    """Verify unique index on vendor_aliases and nullable non-FK audit_events.invoice_id."""
    aliases_table = Base.metadata.tables["vendor_aliases"]
    alias_col = aliases_table.c.alias_normalised
    assert alias_col.unique is True
    assert alias_col.index is True

    audit_table = Base.metadata.tables["audit_events"]
    assert audit_table.c.invoice_id.nullable is True
    assert len(audit_table.c.invoice_id.foreign_keys) == 0


def test_extraction_repository_has_no_update_or_delete() -> None:
    """ExtractionRepository enforces immutability by exposing no update or delete method."""
    assert hasattr(ExtractionRepository, "create")
    assert hasattr(ExtractionRepository, "get")
    assert hasattr(ExtractionRepository, "list_for_invoice")
    assert not hasattr(ExtractionRepository, "update")
    assert not hasattr(ExtractionRepository, "delete")


def test_foreign_key_constraints_exist() -> None:
    """Foreign key constraints must exist on key relational tables."""
    expected_fks: dict[str, set[tuple[str, str]]] = {
        "vendor_aliases": {("vendor_id", "vendors.vendor_id")},
        "po_lines": {("po_number", "purchase_orders.po_number")},
        "extractions": {("invoice_id", "invoices.invoice_id")},
        "po_reservations": {
            ("po_number", "purchase_orders.po_number"),
            ("po_line_id", "po_lines.po_line_id"),
            ("invoice_id", "invoices.invoice_id"),
        },
    }
    for table_name, expected_pairs in expected_fks.items():
        table = Base.metadata.tables[table_name]
        actual_pairs = {
            (fk.parent.name, fk.target_fullname)
            for fk in table.foreign_keys
        }
        assert expected_pairs.issubset(actual_pairs), (
            f"Missing FKs on {table_name}: {expected_pairs - actual_pairs}"
        )


def test_alembic_upgrade_and_downgrade_sqlite(tmp_path: pathlib.Path) -> None:
    """alembic upgrade head and downgrade base work cleanly on a fresh SQLite DB."""
    db_path = tmp_path / "migration_test.db"
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"

    alembic_bin = str(pathlib.Path(sys.executable).parent / "alembic")

    upgrade_proc = subprocess.run(
        [alembic_bin, "upgrade", "head"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert upgrade_proc.returncode == 0, (
        f"alembic upgrade head failed:\n{upgrade_proc.stdout}\n{upgrade_proc.stderr}"
    )

    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        table_names = {row[0] for row in rows}

    assert EXPECTED_TABLES.issubset(table_names)
    assert "alembic_version" in table_names

    # Verify SQLite indexes reflected by SQLAlchemy inspector
    from sqlalchemy import create_engine

    sync_engine = create_engine(f"sqlite:///{db_path}")
    try:
        inspector = inspect(sync_engine)
        invoice_indexes = {idx["name"]: idx for idx in inspector.get_indexes("invoices")}
        assert any(
            idx["column_names"] == ["file_sha256"] and not idx["unique"]
            for idx in invoice_indexes.values()
        )
        alias_indexes = inspector.get_indexes("vendor_aliases")
        assert any(
            idx["column_names"] == ["alias_normalised"] and bool(idx["unique"])
            for idx in alias_indexes
        )
    finally:
        sync_engine.dispose()

    downgrade_proc = subprocess.run(
        [alembic_bin, "downgrade", "base"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert downgrade_proc.returncode == 0, (
        f"alembic downgrade base failed:\n{downgrade_proc.stdout}\n{downgrade_proc.stderr}"
    )

    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        remaining_tables = {row[0] for row in rows}

    assert EXPECTED_TABLES.isdisjoint(remaining_tables)


@pytest.mark.asyncio
async def test_sqlite_wal_fk_and_extraction_repository(tmp_path: pathlib.Path) -> None:
    """Verify WAL mode, FK enforcement, non-unique sha256, and ExtractionRepository."""
    db_path = tmp_path / "repo_test.db"
    test_engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    event.listen(test_engine.sync_engine, "connect", _configure_sqlite_connection)
    session_factory = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    try:
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with session_factory() as session:
            journal_mode = (await session.execute(text("PRAGMA journal_mode;"))).scalar_one()
            fk_enabled = (await session.execute(text("PRAGMA foreign_keys;"))).scalar_one()
            assert str(journal_mode).lower() == "wal"
            assert fk_enabled == 1

            # Non-unique file_sha256 allows two invoice records with identical hash
            inv1 = Invoice(
                file_path="/tmp/a.pdf",
                file_sha256="deadbeef" * 8,
                status="received",
            )
            inv2 = Invoice(
                file_path="/tmp/b.pdf",
                file_sha256="deadbeef" * 8,
                status="received",
            )
            # Audit event without invoice row (intake failure)
            audit = AuditEvent(
                invoice_id=None,
                stage="intake",
                actor="system",
                result="INPUT_UNREADABLE_FILE",
            )
            session.add_all([inv1, inv2, audit])
            await session.commit()

            repo = ExtractionRepository(session)
            ext1 = await repo.create(
                invoice_id=inv1.invoice_id,
                version=1,
                source="machine",
                canonical_json={"schema_version": 1, "invoice_number": "INV-1"},
            )
            ext2 = await repo.create(
                invoice_id=inv1.invoice_id,
                version=2,
                source="human_correction",
                canonical_json={"schema_version": 1, "invoice_number": "INV-1A"},
                created_by="reviewer-1",
            )
            await session.commit()

            fetched = await repo.get(ext1.extraction_id)
            assert fetched is not None
            assert fetched.version == 1

            versions = await repo.list_for_invoice(inv1.invoice_id)
            assert [e.version for e in versions] == [1, 2]
            assert [e.extraction_id for e in versions] == [ext1.extraction_id, ext2.extraction_id]

            # Foreign key violation must raise IntegrityError
            bad_ext = Extraction(
                invoice_id="non-existent-invoice",
                version=1,
                source="machine",
                canonical_json={"schema_version": 1},
            )
            session.add(bad_ext)
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()
    finally:
        await test_engine.dispose()


@pytest.mark.asyncio
async def test_invoice_status_check_constraint_matches_policy_states() -> None:
    """The DB status CHECK and policy consider_states use the same status names."""
    from app.contracts.statuses import INVOICE_STATUSES
    from app.policy.loader import load_policy

    policy = load_policy()
    assert set(policy.duplicates.consider_states).issubset(INVOICE_STATUSES)

    test_engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    session_factory = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    try:
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with session_factory() as session:
            session.add(
                Invoice(
                    file_path="/tmp/bad-status.pdf",
                    file_sha256="bad" * 21,
                    status="pending_review",
                )
            )
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()

            for status in sorted(INVOICE_STATUSES):
                session.add(
                    Invoice(
                        file_path=f"/tmp/{status}.pdf",
                        file_sha256=f"{status:0<64}"[:64],
                        status=status,
                    )
                )
            await session.commit()
    finally:
        await test_engine.dispose()
