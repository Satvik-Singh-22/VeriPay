"""Reservation ledger with row locking (T2.4)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import POLine, POReservation, PurchaseOrder
from app.policy.schema import Policy

_locks: dict[str, asyncio.Lock] = {}


def _lock_for(po_number: str) -> asyncio.Lock:
    if po_number not in _locks:
        _locks[po_number] = asyncio.Lock()
    return _locks[po_number]


async def _ordered_qty(session: AsyncSession, po_number: str) -> Decimal:
    stmt = select(func.coalesce(func.sum(POLine.ordered_qty), 0)).where(
        POLine.po_number == po_number
    )
    val = (await session.execute(stmt)).scalar_one()
    return Decimal(str(val or 0))


async def compute_remaining(
    session: AsyncSession, po_number: str, now: datetime | None = None
) -> tuple[Decimal, Decimal]:
    po = await session.get(PurchaseOrder, po_number)
    if po is None:
        return Decimal(0), Decimal(0)
    # release expired provisional first
    if now is None:
        now = datetime.now(timezone.utc)
    stmt = select(POReservation).where(
        POReservation.po_number == po_number,
        POReservation.state == "provisional",
        POReservation.expires_at.is_not(None),
        POReservation.expires_at < now,
    )
    expired = list((await session.execute(stmt)).scalars().all())
    for r in expired:
        r.state = "released"
        r.released_at = now
        r.reason = (r.reason or "") + " (expired)"
        session.add(r)
    await session.flush()

    stmt = select(POReservation).where(
        POReservation.po_number == po_number,
        POReservation.state.in_(["active", "provisional"]),
    )
    reservations = list((await session.execute(stmt)).scalars().all())
    reserved_amount = sum((r.amount for r in reservations), Decimal(0))
    reserved_qty = sum((r.qty or Decimal(0) for r in reservations), Decimal(0))
    remaining_amount = (po.total_value or Decimal(0)) - reserved_amount
    total_qty = await _ordered_qty(session, po_number)
    remaining_qty = total_qty - reserved_qty
    if remaining_amount < 0:
        remaining_amount = Decimal(0)
    if remaining_qty < 0:
        remaining_qty = Decimal(0)
    return remaining_amount, remaining_qty


async def reserve(
    session: AsyncSession,
    *,
    po_number: str,
    invoice_id: str,
    amount: Decimal,
    qty: Decimal | None = None,
    state: str = "active",
    policy: Policy | None = None,
    reason: str | None = None,
    po_line_id: str | None = None,
    now: datetime | None = None,
) -> POReservation | None:
    if now is None:
        now = datetime.now(timezone.utc)
    lock = _lock_for(po_number)
    async with lock:
        # lock PO row
        stmt = select(PurchaseOrder).where(PurchaseOrder.po_number == po_number)
        bind = session.bind
        if (
            bind is not None
            and getattr(bind, "dialect", None) is not None
            and bind.dialect.name == "postgresql"
        ):
            stmt = stmt.with_for_update()
        po = (await session.execute(stmt)).scalar_one_or_none()
        if po is None:
            return None

        remaining_amount, remaining_qty = await compute_remaining(session, po_number, now=now)
        if amount > remaining_amount:
            return None
        if qty is not None and qty > remaining_qty:
            return None

        expires_at = None
        if (
            state == "provisional"
            and policy is not None
            and policy.reservations.provisional_for_review
        ):
            expires_at = now + timedelta(days=policy.reservations.provisional_expiry_days)

        reservation = POReservation(
            po_number=po_number,
            po_line_id=po_line_id,
            invoice_id=invoice_id,
            amount=amount,
            qty=qty,
            state=state,
            expires_at=expires_at,
            reason=reason,
        )
        session.add(reservation)
        await session.flush()
        await session.refresh(reservation)
        return reservation


async def convert_for_invoice(
    session: AsyncSession,
    invoice_id: str,
    state: str,
    now: datetime | None = None,
) -> int:
    """Move an invoice's live reservations to *state* (for example provisional to active)."""
    if now is None:
        now = datetime.now(timezone.utc)
    stmt = select(POReservation).where(
        POReservation.invoice_id == invoice_id,
        POReservation.state.in_(["active", "provisional"]),
    )
    rows = list((await session.execute(stmt)).scalars().all())
    for reservation in rows:
        reservation.state = state
        if state == "active":
            reservation.expires_at = None
        if state == "released":
            reservation.released_at = now
        session.add(reservation)
    await session.flush()
    return len(rows)


async def release_for_invoice(
    session: AsyncSession, invoice_id: str, reason: str | None = None, now: datetime | None = None
) -> int:
    if now is None:
        now = datetime.now(timezone.utc)
    stmt = select(POReservation).where(
        POReservation.invoice_id == invoice_id,
        POReservation.state.in_(["active", "provisional"]),
    )
    rows = list((await session.execute(stmt)).scalars().all())
    for r in rows:
        r.state = "released"
        r.released_at = now
        if reason:
            r.reason = (r.reason or "") + f" ({reason})"
        session.add(r)
    await session.flush()
    return len(rows)


async def release_expired(session: AsyncSession, now: datetime | None = None) -> int:
    if now is None:
        now = datetime.now(timezone.utc)
    stmt = select(POReservation).where(
        POReservation.state == "provisional",
        POReservation.expires_at.is_not(None),
        POReservation.expires_at < now,
    )
    rows = list((await session.execute(stmt)).scalars().all())
    for r in rows:
        r.state = "released"
        r.released_at = now
        r.reason = (r.reason or "") + " (expired)"
        session.add(r)
    await session.flush()
    return len(rows)
