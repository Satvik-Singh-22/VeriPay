"""Tests for T2.2 PO candidate search and scoring."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.contracts.invoice import CanonicalInvoice, Vendor
from app.db.models import POLine, PurchaseOrder
from app.db.models import Vendor as DBVendor
from app.evidence.po_candidates import gather_po_candidates
from app.policy.loader import get_active_policy


@pytest.mark.asyncio
async def test_exact_po_selects(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        v = DBVendor(legal_name="V", status="approved", allowed_currencies=["INR"])
        session.add(v)
        await session.flush()
        po = PurchaseOrder(
            po_number="PO-1",
            vendor_id=v.vendor_id,
            status="open",
            currency="INR",
            tax_basis="exclusive",
            total_value=1000,
        )
        session.add(po)
        await session.commit()
        inv = CanonicalInvoice(
            vendor=Vendor(name="V"),
            invoice_number="INV",
            invoice_date=__import__("datetime").date(2026, 1, 1),
            currency="INR",
            grand_total=1000,
            po_number="PO-1",
        )
        ev = await gather_po_candidates(session, inv, v.vendor_id, get_active_policy())
        assert ev.exact_match is True
        assert ev.selected_po == "PO-1"
        assert ev.selection_basis == "exact"


@pytest.mark.asyncio
async def test_no_po_outside_table(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        inv = CanonicalInvoice(
            vendor=Vendor(name="V"),
            invoice_number="INV",
            invoice_date=__import__("datetime").date(2026, 1, 1),
            currency="INR",
            grand_total=1000,
            po_number="PO-999",
        )
        ev = await gather_po_candidates(session, inv, None, get_active_policy())
        assert ev.selected_po is None
        assert ev.exact_match is False


@pytest.mark.asyncio
async def test_ambiguous_two_pos_no_autoselect(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        v = DBVendor(legal_name="V", status="approved", allowed_currencies=["INR"])
        session.add(v)
        await session.flush()
        for i in (1, 2):
            po = PurchaseOrder(
                po_number=f"PO-{i}",
                vendor_id=v.vendor_id,
                status="open",
                currency="INR",
                tax_basis="exclusive",
                total_value=1000,
            )
            session.add(po)
            await session.flush()
            session.add(
                POLine(
                    po_number=f"PO-{i}",
                    ordered_qty=10,
                    unit_price=100,
                    tax_rate=0,
                    description="Widget",
                )
            )
        await session.commit()
        inv = CanonicalInvoice(
            vendor=Vendor(name="V"),
            invoice_number="INV",
            invoice_date=__import__("datetime").date(2026, 1, 1),
            currency="INR",
            grand_total=1000,
            line_items=[],
        )
        # add a line to match both equally
        from app.contracts.invoice import LineItem

        inv.line_items = [
            LineItem(description="Widget", quantity=10, unit_price=100, line_total=1000)
        ]
        ev = await gather_po_candidates(session, inv, v.vendor_id, get_active_policy())
        # both score similarly -> ambiguous, no selection
        assert ev.selected_po is None
        assert len(ev.candidates) == 2
