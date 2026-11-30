"""Tests for T2.3 duplicate detection."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.contracts.invoice import CanonicalInvoice, Vendor
from app.db.models import Invoice
from app.db.repositories import ExtractionRepository
from app.evidence.duplicates import gather_duplicates


@pytest.mark.asyncio
async def test_exact_duplicate_detected(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        inv1 = await _make_invoice(session, "INV-1042", 1000, "hash1")
        inv2_row = Invoice(file_path="x", file_sha256="hash2", status="approved")
        session.add(inv2_row)
        await session.flush()
        await ExtractionRepository(session).create(
            invoice_id=inv2_row.invoice_id,
            version=1,
            source="machine",
            canonical_json=CanonicalInvoice(
                vendor=Vendor(name="Acme"),
                invoice_number="INV 1042",
                invoice_date=date(2026, 1, 1),
                currency="INR",
                grand_total=1000,
            ).model_dump(mode="json"),
        )
        await session.commit()
        inv = CanonicalInvoice(
            vendor=Vendor(name="Acme"),
            invoice_number="INV-1042",
            invoice_date=date(2026, 1, 1),
            currency="INR",
            grand_total=1000,
        )
        ev = await gather_duplicates(session, inv, invoice_id=inv1, file_sha256="hash3")
        assert any(h.classification == "exact" for h in ev.hits)


@pytest.mark.asyncio
async def test_number_reuse(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        row = Invoice(file_path="x", file_sha256="h", status="approved")
        session.add(row)
        await session.flush()
        await ExtractionRepository(session).create(
            invoice_id=row.invoice_id,
            version=1,
            source="machine",
            canonical_json=CanonicalInvoice(
                vendor=Vendor(name="Acme"),
                invoice_number="INV-1042",
                invoice_date=date(2026, 1, 1),
                currency="INR",
                grand_total=500,
            ).model_dump(mode="json"),
        )
        await session.commit()
        inv = CanonicalInvoice(
            vendor=Vendor(name="Acme"),
            invoice_number="INV-1042",
            invoice_date=date(2026, 1, 1),
            currency="INR",
            grand_total=1000,
        )
        ev = await gather_duplicates(session, inv, file_sha256="h2")
        assert any(h.classification == "number_reuse" for h in ev.hits)


@pytest.mark.asyncio
async def test_unrelated_not_flagged(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        row = Invoice(file_path="x", file_sha256="h", status="approved")
        session.add(row)
        await session.flush()
        await ExtractionRepository(session).create(
            invoice_id=row.invoice_id,
            version=1,
            source="machine",
            canonical_json=CanonicalInvoice(
                vendor=Vendor(name="Other"),
                invoice_number="INV-999",
                invoice_date=date(2026, 2, 2),
                currency="INR",
                grand_total=50,
            ).model_dump(mode="json"),
        )
        await session.commit()
        inv = CanonicalInvoice(
            vendor=Vendor(name="Acme"),
            invoice_number="INV-1042",
            invoice_date=date(2026, 1, 1),
            currency="INR",
            grand_total=1000,
        )
        ev = await gather_duplicates(session, inv, file_sha256="h2")
        assert ev.hits == []


async def _make_invoice(session, number, total, hsh):
    row = Invoice(file_path="x", file_sha256=hsh, status="approved")
    session.add(row)
    await session.flush()
    await ExtractionRepository(session).create(
        invoice_id=row.invoice_id,
        version=1,
        source="machine",
        canonical_json=CanonicalInvoice(
            vendor=Vendor(name="Acme"),
            invoice_number=number,
            invoice_date=__import__("datetime").date(2026, 1, 1),
            currency="INR",
            grand_total=total,
        ).model_dump(mode="json"),
    )
    await session.commit()
    return row.invoice_id
