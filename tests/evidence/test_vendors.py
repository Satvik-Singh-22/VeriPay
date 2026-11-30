"""Tests for T2.1 vendor evidence gathering."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.contracts.invoice import CanonicalInvoice, Vendor
from app.db.models import Vendor as DBVendor
from app.db.models import VendorAlias
from app.evidence.vendors import gather_vendor_evidence


@pytest.mark.asyncio
async def test_known_alias_resolves(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        v = DBVendor(
            legal_name="ABC Supplies Pvt Ltd",
            tax_id="27AAAAA0000A1Z5",
            status="approved",
            allowed_currencies=["INR"],
            bank_account_hash="hash1",
        )
        session.add(v)
        await session.flush()
        session.add(VendorAlias(vendor_id=v.vendor_id, alias_normalised="ABC SUPPLIES"))
        await session.commit()

        inv = CanonicalInvoice(
            vendor=Vendor(name="ABC Supplies", tax_id="27AAAAA0000A1Z5", bank_account="hash1"),
            invoice_number="INV-1",
            invoice_date=__import__("datetime").date(2026, 1, 1),
            currency="INR",
            grand_total=100,
        )
        ev = await gather_vendor_evidence(session, inv)
        assert ev.is_unknown is False
        assert ev.match_basis == "alias"
        assert ev.status == "approved"
        assert ev.tax_id_match is True
        assert ev.bank_details_changed is False


@pytest.mark.asyncio
async def test_unknown_vendor(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        inv = CanonicalInvoice(
            vendor=Vendor(name="Nobody Inc"),
            invoice_number="INV-2",
            invoice_date=__import__("datetime").date(2026, 1, 1),
            currency="INR",
            grand_total=100,
        )
        ev = await gather_vendor_evidence(session, inv)
        assert ev.is_unknown is True


@pytest.mark.asyncio
async def test_pending_and_blocked_statuses(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        for status, name in (("pending", "Pending Traders"), ("blocked", "Blocked Traders")):
            v = DBVendor(legal_name=name, tax_id=None, status=status, allowed_currencies=["INR"])
            session.add(v)
            await session.flush()
            session.add(VendorAlias(vendor_id=v.vendor_id, alias_normalised=name.upper()))
            await session.commit()
            inv = CanonicalInvoice(
                vendor=Vendor(name=name),
                invoice_number="INV",
                invoice_date=__import__("datetime").date(2026, 1, 1),
                currency="INR",
                grand_total=10,
            )
            ev = await gather_vendor_evidence(session, inv)
            assert ev.status == status
        # just ensure last
        assert ev.status == "blocked"


@pytest.mark.asyncio
async def test_tax_id_conflict(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        v = DBVendor(
            legal_name="Y Co",
            tax_id="27AAAAA0000A1Z5",
            status="approved",
            allowed_currencies=["INR"],
        )
        session.add(v)
        await session.flush()
        session.add(VendorAlias(vendor_id=v.vendor_id, alias_normalised="Y CO"))
        await session.commit()
        inv = CanonicalInvoice(
            vendor=Vendor(name="Y Co", tax_id="27BBBBB0000B1Z5"),
            invoice_number="INV",
            invoice_date=__import__("datetime").date(2026, 1, 1),
            currency="INR",
            grand_total=10,
        )
        ev = await gather_vendor_evidence(session, inv)
        assert ev.tax_id_match is False


@pytest.mark.asyncio
async def test_changed_bank_details(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        v = DBVendor(
            legal_name="Z Co",
            tax_id=None,
            status="approved",
            allowed_currencies=["INR"],
            bank_account_hash="orig",
        )
        session.add(v)
        await session.flush()
        session.add(VendorAlias(vendor_id=v.vendor_id, alias_normalised="Z CO"))
        await session.commit()
        inv = CanonicalInvoice(
            vendor=Vendor(name="Z Co", bank_account="changed"),
            invoice_number="INV",
            invoice_date=__import__("datetime").date(2026, 1, 1),
            currency="INR",
            grand_total=10,
        )
        ev = await gather_vendor_evidence(session, inv)
        assert ev.bank_details_changed is True


@pytest.mark.asyncio
async def test_similar_name_not_auto_accepted(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        v = DBVendor(
            legal_name="ABC Supplies Pvt Ltd",
            tax_id=None,
            status="approved",
            allowed_currencies=["INR"],
        )
        session.add(v)
        await session.flush()
        # no alias added
        await session.commit()
        inv = CanonicalInvoice(
            vendor=Vendor(name="ABC Supply"),
            invoice_number="INV",
            invoice_date=__import__("datetime").date(2026, 1, 1),
            currency="INR",
            grand_total=10,
        )
        ev = await gather_vendor_evidence(session, inv)
        # normalised keys differ (SUPPLY vs SUPPLIES) -> unknown
        assert ev.is_unknown is True
