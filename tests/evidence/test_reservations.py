"""Tests for T2.4 reservation ledger."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.db.models import POLine, PurchaseOrder
from app.db.models import Vendor as DBVendor
from app.evidence.reservations import compute_remaining, release_for_invoice, reserve
from app.policy.loader import get_active_policy


@pytest.mark.asyncio
async def test_reserve_60_then_40_then_10(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        v = DBVendor(legal_name="V", status="approved", allowed_currencies=["INR"])
        session.add(v)
        await session.flush()
        po = PurchaseOrder(
            po_number="PO-R",
            vendor_id=v.vendor_id,
            status="open",
            currency="INR",
            tax_basis="exclusive",
            total_value=100000,
        )
        session.add(po)
        await session.flush()
        session.add(
            POLine(po_number="PO-R", ordered_qty=100, unit_price=1000, tax_rate=0, description="x")
        )
        await session.commit()

        policy = get_active_policy()
        r1 = await reserve(
            session,
            po_number="PO-R",
            invoice_id="i1",
            amount=Decimal(60000),
            qty=Decimal(60),
            state="active",
            policy=policy,
        )
        assert r1 is not None
        await session.commit()
        r2 = await reserve(
            session,
            po_number="PO-R",
            invoice_id="i2",
            amount=Decimal(40000),
            qty=Decimal(40),
            state="active",
            policy=policy,
        )
        assert r2 is not None
        await session.commit()
        rem_amt, rem_qty = await compute_remaining(session, "PO-R")
        assert rem_amt == 0
        r3 = await reserve(
            session,
            po_number="PO-R",
            invoice_id="i3",
            amount=Decimal(10000),
            qty=Decimal(10),
            state="active",
            policy=policy,
        )
        assert r3 is None


@pytest.mark.asyncio
async def test_provisional_expiry_release(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        v = DBVendor(legal_name="V2", status="approved", allowed_currencies=["INR"])
        session.add(v)
        await session.flush()
        po = PurchaseOrder(
            po_number="PO-E",
            vendor_id=v.vendor_id,
            status="open",
            currency="INR",
            tax_basis="exclusive",
            total_value=1000,
        )
        session.add(po)
        await session.commit()
        policy = get_active_policy()
        past = datetime.now(timezone.utc) - timedelta(days=30)
        r = await reserve(
            session,
            po_number="PO-E",
            invoice_id="i",
            amount=Decimal(100),
            state="provisional",
            policy=policy,
            now=past,
        )
        assert r is not None
        await session.commit()
        # now expired
        amt, _ = await compute_remaining(session, "PO-E")
        assert amt == 1000


@pytest.mark.asyncio
async def test_release_for_invoice(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        v = DBVendor(legal_name="V3", status="approved", allowed_currencies=["INR"])
        session.add(v)
        await session.flush()
        po = PurchaseOrder(
            po_number="PO-L",
            vendor_id=v.vendor_id,
            status="open",
            currency="INR",
            tax_basis="exclusive",
            total_value=1000,
        )
        session.add(po)
        await session.commit()
        policy = get_active_policy()
        await reserve(
            session,
            po_number="PO-L",
            invoice_id="i",
            amount=Decimal(200),
            state="active",
            policy=policy,
        )
        await session.commit()
        n = await release_for_invoice(session, "i", reason="rejected")
        await session.commit()
        assert n == 1
        amt, _ = await compute_remaining(session, "PO-L")
        assert amt == 1000


@pytest.mark.asyncio
async def test_concurrency_one_reserves(session_factory: async_sessionmaker) -> None:
    async with session_factory() as session:
        v = DBVendor(legal_name="V4", status="approved", allowed_currencies=["INR"])
        session.add(v)
        await session.flush()
        po = PurchaseOrder(
            po_number="PO-C",
            vendor_id=v.vendor_id,
            status="open",
            currency="INR",
            tax_basis="exclusive",
            total_value=100,
        )
        session.add(po)
        await session.commit()

    import asyncio

    async def worker():
        async with session_factory() as s:
            policy = get_active_policy()
            r = await reserve(
                s,
                po_number="PO-C",
                invoice_id=f"i-{id(s)}",
                amount=Decimal(100),
                state="active",
                policy=policy,
            )
            await s.commit()
            return r is not None

    results = await asyncio.gather(*[worker() for _ in range(2)])
    assert sum(1 for r in results if r) == 1
