"""T3.2 corrections create a new extraction version and re-run the decision."""

from __future__ import annotations

import pathlib

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.policy.loader import get_active_policy
from app.review.corrections import apply_correction
from tests.support import fixtures
from tests.support.pipeline import load_reference, run_document


@pytest.fixture
def storage_root(tmp_path: pathlib.Path, monkeypatch) -> pathlib.Path:
    root = tmp_path / "storage"
    monkeypatch.setattr("app.storage.settings.storage_dir", str(root))
    return root


@pytest.mark.asyncio
async def test_correction_creates_new_version_and_keeps_original(
    session_factory: async_sessionmaker, storage_root: pathlib.Path
) -> None:
    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.clean_text_exact_po(), policy)
        original_extraction_id = run.extraction_id
        original_total = run.canonical.grand_total

        record = await apply_correction(
            session,
            await _invoice(session, run.invoice_id),
            policy,
            changes={"grand_total": "60000.00"},
            reason="vendor confirmed a different total",
            actor="reviewer",
        )
        await session.commit()

        assert record.canonical.grand_total == __import__("decimal").Decimal("60000.00")
        assert record.extraction.extraction_id != original_extraction_id
        assert record.extraction.source == "human_correction"
        assert record.extraction.created_by == "reviewer"

        # Original machine extraction is still retrievable and unchanged.
        from app.db.repositories import ExtractionRepository

        original = await ExtractionRepository(session).get(original_extraction_id)
        assert original is not None
        assert original.source == "machine"
        assert str(original.canonical_json["grand_total"]) == str(original_total)


@pytest.mark.asyncio
async def test_correction_normalises_and_audit_is_written(
    session_factory: async_sessionmaker, storage_root: pathlib.Path
) -> None:
    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.clean_text_exact_po(), policy)
        invoice = await _invoice(session, run.invoice_id)
        await apply_correction(
            session,
            invoice,
            policy,
            changes={"invoice_date": "2026-12-01", "currency": "inr"},
            reason="date and currency corrected",
            actor="reviewer",
        )
        await session.commit()

        assert str(invoice.status) == "decided"
        from app.db.repositories import AuditRepository

        events = await AuditRepository(session).list_for_invoice(run.invoice_id)
        stages = [event.stage for event in events]
        assert "correction" in stages

        from sqlalchemy import select

        from app.db.models import ReviewAction

        actions = list(
            (
                await session.execute(
                    select(ReviewAction).where(ReviewAction.invoice_id == run.invoice_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(actions) == 1
        assert actions[0].action == "correct_field"
        assert actions[0].before_json["currency"] == "INR"
        assert actions[0].after_json["currency"] == "INR"
        assert actions[0].reason == "date and currency corrected"


@pytest.mark.asyncio
async def test_correction_that_breaks_rule_or_creates_duplicate_is_caught(
    session_factory: async_sessionmaker, storage_root: pathlib.Path
) -> None:
    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        first = await run_document(session, fixtures.clean_text_exact_po(), policy)
        assert first.decision == "APPROVED"

        # Second invoice has a different number and PO-100000 so it's initially APPROVED.
        second = await run_document(session, fixtures.split_po_invoice(10, 10000), policy)
        assert second.decision == "APPROVED"

        invoice = await _invoice(session, second.invoice_id)
        # Correcting grand_total to break PO amount tolerance must be caught by decide().
        record = await apply_correction(
            session,
            invoice,
            policy,
            changes={"grand_total": "99999.00"},
            reason="testing tolerance breach",
            actor="reviewer",
        )
        await session.commit()
        assert record.result.decision == "NEEDS_REVIEW"
        assert any(
            f.reason_code == "AMOUNT_VARIANCE_HIGH" for f in record.result.findings
        )

        # Correcting invoice_number + vendor + grand_total to match `first` triggers duplicate.
        dup_record = await apply_correction(
            session,
            invoice,
            policy,
            changes={"invoice_number": "INV-1042", "grand_total": "59000.00"},
            reason="matching first invoice",
            actor="reviewer",
        )
        await session.commit()
        assert dup_record.result.decision in {"NEEDS_REVIEW", "REJECTED"}
        assert any(
            f.reason_code in {"DUPLICATE_LIKELY", "DUPLICATE_CONFIRMED"}
            for f in dup_record.result.findings
        )


@pytest.mark.asyncio
async def test_correction_rejects_empty_reason(
    session_factory: async_sessionmaker, storage_root: pathlib.Path
) -> None:
    from app.review.errors import ReviewValidationError

    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.clean_text_exact_po(), policy)
        invoice = await _invoice(session, run.invoice_id)
        with pytest.raises(ReviewValidationError):
            await apply_correction(
                session,
                invoice,
                policy,
                changes={"grand_total": "60000.00"},
                reason="   ",
                actor="reviewer",
            )


async def _invoice(session, invoice_id: str):
    from app.db.repositories import InvoiceRepository

    return await InvoiceRepository(session).get(invoice_id)
