"""Tests for the T0.5 reference-data importers."""

from __future__ import annotations

import csv
import os
import pathlib
import subprocess
import sys
from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
from openpyxl import Workbook
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.base import Base
from app.db.importers import (
    DATASET_FILES,
    EXCEL_SHEETS,
    ImportFormatError,
    import_po_lines_csv,
    import_purchase_orders_csv,
    import_reference_csv,
    import_reference_excel,
    import_vendors_csv,
)
from app.db.models import POLine, PurchaseOrder, Vendor, VendorAlias
from app.db.session import _configure_sqlite_connection

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
REFERENCE_DIR = REPO_ROOT / "fixtures" / "reference"
EXPECTED_ROWS = 4 + 4 + 9 + 9  # vendors, aliases, purchase orders, PO lines


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db_session:
        yield db_session
    await engine.dispose()


def _write_csv(path: pathlib.Path, header: str, rows: list[str]) -> pathlib.Path:
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return path


def _write_workbook(path: pathlib.Path) -> pathlib.Path:
    workbook = Workbook()
    workbook.remove(workbook.active)
    for dataset, sheet_name in EXCEL_SHEETS.items():
        sheet = workbook.create_sheet(sheet_name)
        with (REFERENCE_DIR / DATASET_FILES[dataset]).open(
            newline="", encoding="utf-8"
        ) as handle:
            for row in csv.reader(handle):
                sheet.append(row)
    workbook.save(path)
    return path


async def test_import_reference_csv_is_idempotent(session: AsyncSession) -> None:
    """The sample CSVs load once and re-running leaves every row unchanged."""
    first = await import_reference_csv(session, REFERENCE_DIR)
    await session.commit()

    assert first.errors == []
    assert first.inserted == EXPECTED_ROWS
    assert first.updated == 0
    assert first.unchanged == 0

    second = await import_reference_csv(session, REFERENCE_DIR)
    await session.commit()

    assert second.errors == []
    assert second.inserted == 0
    assert second.updated == 0
    assert second.unchanged == EXPECTED_ROWS

    assert (await session.execute(select(func.count()).select_from(Vendor))).scalar_one() == 4
    assert (await session.execute(select(func.count()).select_from(VendorAlias))).scalar_one() == 4
    assert (
        await session.execute(select(func.count()).select_from(PurchaseOrder))
    ).scalar_one() == 9
    assert (await session.execute(select(func.count()).select_from(POLine))).scalar_one() == 9


async def test_sample_data_covers_required_scenarios(session: AsyncSession) -> None:
    """The samples include every vendor status, tax basis, and the split/11,800 POs."""
    await import_reference_csv(session, REFERENCE_DIR)
    await session.commit()

    vendor_statuses = set((await session.execute(select(Vendor.status))).scalars().all())
    assert vendor_statuses == {"approved", "pending", "blocked"}

    tax_bases = set((await session.execute(select(PurchaseOrder.tax_basis))).scalars().all())
    assert tax_bases == {"inclusive", "exclusive"}

    abc = await session.get(Vendor, "V-001")
    assert abc is not None
    assert abc.legal_name == "ABC Supplies Pvt Ltd"
    assert abc.tax_id == "27AAAAA0000A1Z5"
    assert abc.allowed_currencies == ["INR", "USD"]

    split_po = await session.get(PurchaseOrder, "PO-100000")
    assert split_po is not None
    assert split_po.total_value == Decimal("100000")

    tolerance_po = await session.get(PurchaseOrder, "PO-11800")
    assert tolerance_po is not None
    assert tolerance_po.total_value == Decimal("11800")
    assert tolerance_po.tax_basis == "exclusive"

    alias = (
        await session.execute(
            select(VendorAlias).where(VendorAlias.alias_normalised == "ABC SUPPLIES")
        )
    ).scalar_one()
    assert alias.vendor_id == "V-001"


async def test_bad_rows_are_reported_not_silently_dropped(
    session: AsyncSession, tmp_path: pathlib.Path
) -> None:
    """Invalid and duplicate rows are reported while valid rows still load."""
    path = _write_csv(
        tmp_path / "vendors.csv",
        "vendor_id,legal_name,tax_id,status,allowed_currencies,payment_terms,bank_account_hash",
        [
            "V-001,Good Vendor,,approved,INR,Net 30,",
            "V-002,Bad Status,,suspended,INR,Net 30,",
            "V-003,,,approved,INR,Net 30,",
            "V-001,Duplicate,,approved,INR,Net 30,",
        ],
    )

    report = await import_vendors_csv(session, path)
    await session.commit()

    assert report.inserted == 1
    assert len(report.errors) == 3
    assert {error.row_number for error in report.errors} == {3, 4, 5}
    messages = " | ".join(error.message for error in report.errors)
    assert "status must be one of" in messages
    assert "legal_name is required" in messages
    assert "duplicate vendor_id" in messages

    assert await session.get(Vendor, "V-001") is not None
    assert await session.get(Vendor, "V-002") is None
    assert await session.get(Vendor, "V-003") is None


async def test_missing_columns_raise_format_error(
    session: AsyncSession, tmp_path: pathlib.Path
) -> None:
    """A malformed header fails before any rows are written."""
    path = _write_csv(
        tmp_path / "vendors.csv",
        "vendor_id,status",
        ["V-001,approved"],
    )

    with pytest.raises(ImportFormatError, match="legal_name"):
        await import_vendors_csv(session, path)

    assert (await session.execute(select(func.count()).select_from(Vendor))).scalar_one() == 0


async def test_unknown_foreign_keys_are_reported(
    session: AsyncSession, tmp_path: pathlib.Path
) -> None:
    """POs and PO lines referencing missing parents are rejected per row."""
    session.add(
        Vendor(
            vendor_id="V-001",
            legal_name="Good Vendor",
            status="approved",
            allowed_currencies=["INR"],
        )
    )
    await session.flush()

    po_path = _write_csv(
        tmp_path / "purchase_orders.csv",
        "po_number,vendor_id,po_date,status,currency,tax_basis,total_value",
        [
            "PO-1,V-001,2026-11-01,open,INR,exclusive,1000",
            "PO-2,V-999,2026-11-01,open,INR,exclusive,1000",
        ],
    )
    po_report = await import_purchase_orders_csv(session, po_path)
    await session.commit()

    assert po_report.inserted == 1
    assert len(po_report.errors) == 1
    assert "vendor_id 'V-999' does not exist" in po_report.errors[0].message

    line_path = _write_csv(
        tmp_path / "po_lines.csv",
        "po_line_id,po_number,sku,description,ordered_qty,unit,unit_price,tax_rate",
        [
            "POL-1,PO-1,SKU-1,Item,1,NOS,1000,0",
            "POL-2,PO-999,SKU-2,Item,1,NOS,1000,0",
        ],
    )
    line_report = await import_po_lines_csv(session, line_path)
    await session.commit()

    assert line_report.inserted == 1
    assert len(line_report.errors) == 1
    assert "po_number 'PO-999' does not exist" in line_report.errors[0].message


async def test_import_reference_excel_matches_csv(
    session: AsyncSession, tmp_path: pathlib.Path
) -> None:
    """The Excel importer reads the same four sheets as the CSV samples."""
    workbook_path = _write_workbook(tmp_path / "reference.xlsx")

    report = await import_reference_excel(session, workbook_path)
    await session.commit()

    assert report.errors == []
    assert report.inserted == EXPECTED_ROWS
    assert (await session.execute(select(func.count()).select_from(Vendor))).scalar_one() == 4
    assert (
        await session.execute(select(func.count()).select_from(PurchaseOrder))
    ).scalar_one() == 9

    vendor = await session.get(Vendor, "V-001")
    assert vendor is not None
    assert vendor.allowed_currencies == ["INR", "USD"]


async def test_missing_reference_file_raises_format_error(
    session: AsyncSession, tmp_path: pathlib.Path
) -> None:
    """A missing dataset file is a structural error, not a silent no-op."""
    with pytest.raises(ImportFormatError, match="missing reference file"):
        await import_reference_csv(session, tmp_path)


def test_load_fixtures_script_runs_twice(tmp_path: pathlib.Path) -> None:
    """README's load command applies the sample data and is idempotent."""
    db_path = tmp_path / "fixtures.db"
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path}"
    alembic_bin = str(pathlib.Path(sys.executable).parent / "alembic")

    upgrade = subprocess.run(
        [alembic_bin, "upgrade", "head"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert upgrade.returncode == 0, f"{upgrade.stdout}\n{upgrade.stderr}"

    first = subprocess.run(
        [sys.executable, "-m", "scripts.load_fixtures"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert first.returncode == 0, f"{first.stdout}\n{first.stderr}"
    assert f"inserted={EXPECTED_ROWS}" in first.stdout
    assert "errors=0" in first.stdout

    second = subprocess.run(
        [sys.executable, "-m", "scripts.load_fixtures"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    assert second.returncode == 0, f"{second.stdout}\n{second.stderr}"
    assert f"unchanged={EXPECTED_ROWS}" in second.stdout
    assert "errors=0" in second.stdout
