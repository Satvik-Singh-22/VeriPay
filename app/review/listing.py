"""Filtered invoice listing shared by the JSON API and dashboard UI (T4.1)."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import DecisionRun, Extraction, Invoice


async def _latest_run(session: AsyncSession, invoice_id: str) -> DecisionRun | None:
    stmt = (
        select(DecisionRun)
        .where(DecisionRun.invoice_id == invoice_id)
        .order_by(DecisionRun.created_at.desc(), DecisionRun.decision_run_id.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def _latest_extraction(session: AsyncSession, invoice_id: str) -> Extraction | None:
    stmt = (
        select(Extraction)
        .where(Extraction.invoice_id == invoice_id)
        .order_by(Extraction.version.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


def _parse_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        return None


async def list_invoices(
    session: AsyncSession,
    *,
    status: str | None = None,
    decision: str | None = None,
    vendor: str | None = None,
    q: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    """Return filtered invoice summaries ordered newest-first.

    ``counts`` describes every matched invoice, not just the requested page, so
    the queue header stays accurate while paging. ``q`` matches the invoice
    number, vendor name or invoice id.
    """
    stmt = select(Invoice).order_by(Invoice.received_at.desc())
    if status:
        stmt = stmt.where(Invoice.status == status)

    invoices = list((await session.execute(stmt)).scalars().all())
    start_date = _parse_date(date_from)
    end_date = _parse_date(date_to)
    vendor_query = vendor.strip().lower() if vendor and vendor.strip() else None
    text_query = q.strip().lower() if q and q.strip() else None

    matched: list[dict[str, Any]] = []
    for invoice in invoices:
        received_day = invoice.received_at.date() if invoice.received_at else None
        if start_date and (received_day is None or received_day < start_date):
            continue
        if end_date and (received_day is None or received_day > end_date):
            continue

        run = await _latest_run(session, invoice.invoice_id)
        row_decision = run.decision if run is not None else None
        if decision and row_decision != decision:
            continue

        extraction = await _latest_extraction(session, invoice.invoice_id)
        canonical = extraction.canonical_json if extraction is not None else {}
        vendor_block = canonical.get("vendor") if isinstance(canonical, dict) else None
        vendor_name = vendor_block.get("name") if isinstance(vendor_block, dict) else None
        if not vendor_name and run is not None and isinstance(run.evidence_json, dict):
            ev_vendor = run.evidence_json.get("vendor")
            if isinstance(ev_vendor, dict):
                vendor_name = ev_vendor.get("legal_name") or ev_vendor.get("matched_name")

        if vendor_query:
            if not vendor_name or vendor_query not in str(vendor_name).lower():
                continue

        invoice_number = canonical.get("invoice_number") if isinstance(canonical, dict) else None
        if text_query:
            haystack = " ".join(
                part
                for part in (
                    str(vendor_name or ""),
                    str(invoice_number or ""),
                    invoice.invoice_id,
                )
            ).lower()
            if text_query not in haystack:
                continue

        matched.append(
            {
                "invoice_id": invoice.invoice_id,
                "status": invoice.status,
                "decision": row_decision,
                "vendor_name": vendor_name,
                "invoice_number": invoice_number,
                "grand_total": canonical.get("grand_total")
                if isinstance(canonical, dict)
                else None,
                "currency": canonical.get("currency") if isinstance(canonical, dict) else None,
                "received_at": invoice.received_at.isoformat() if invoice.received_at else None,
                "received_display": invoice.received_at.strftime("%Y-%m-%d %H:%M")
                if invoice.received_at
                else "",
            }
        )

    total = len(matched)
    counts = {
        "approved": sum(1 for row in matched if row["decision"] == "APPROVED"),
        "needs_review": sum(1 for row in matched if row["decision"] == "NEEDS_REVIEW"),
        "rejected": sum(1 for row in matched if row["decision"] == "REJECTED"),
        "undecided": sum(1 for row in matched if row["decision"] is None),
    }
    page = matched[offset : offset + limit]
    return {"total": total, "counts": counts, "items": page}


__all__ = ["list_invoices"]
