"""PO candidate search, scoring and human selection (T2.2, T3.3)."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.evidence import POCandidate, POEvidence
from app.contracts.invoice import CanonicalInvoice
from app.db.models import POCandidate as POCandidateRow
from app.db.models import POLine, PurchaseOrder
from app.policy.schema import Policy


def _tokens(text: str | None) -> set[str]:
    if not text:
        return set()
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _closeness(a: float | None, b: float | None) -> float:
    if a is None or b is None:
        return 0.0
    if a == 0 and b == 0:
        return 1.0
    denom = max(abs(a), abs(b), 1e-9)
    return max(0.0, 1.0 - abs(a - b) / denom)


def _score_po(
    invoice: CanonicalInvoice, po: PurchaseOrder, lines: list[POLine], weights: Any
) -> tuple[float, dict[str, float]]:
    inv_lines = invoice.line_items or []
    # sku
    po_skus = {(pl.sku or "").strip().lower() for pl in lines if pl.sku}
    inv_skus = {(li.sku or "").strip().lower() for li in inv_lines if li.sku}
    sku_score = 1.0 if (po_skus and inv_skus and (po_skus & inv_skus)) else 0.0
    if not po_skus or not inv_skus:
        sku_score = 0.0

    # description
    po_desc_tokens = _tokens(" ".join((pl.description or "") for pl in lines))
    inv_desc_tokens = _tokens(" ".join((li.description or "") for li in inv_lines))
    if po_desc_tokens and inv_desc_tokens:
        inter = len(po_desc_tokens & inv_desc_tokens)
        union = len(po_desc_tokens | inv_desc_tokens)
        desc_score = inter / union if union else 0.0
    else:
        desc_score = 0.0

    # quantity
    po_qty = float(sum((pl.ordered_qty or 0) for pl in lines))
    inv_qty = float(sum((li.quantity or 0) for li in inv_lines))
    qty_score = _closeness(inv_qty, po_qty) if (po_qty or inv_qty) else 0.0

    # unit price
    po_prices = [float(pl.unit_price) for pl in lines if pl.unit_price is not None]
    inv_prices = [float(li.unit_price) for li in inv_lines if li.unit_price is not None]
    po_avg = (sum(po_prices) / len(po_prices)) if po_prices else None
    inv_avg = (sum(inv_prices) / len(inv_prices)) if inv_prices else None
    price_score = _closeness(inv_avg, po_avg)

    # date proximity
    if invoice.invoice_date and po.po_date:
        delta = abs((invoice.invoice_date - po.po_date).days)
        date_score = max(0.0, 1.0 - delta / 30.0)
    else:
        date_score = 0.0

    # total amount
    inv_total = float(invoice.grand_total) if invoice.grand_total is not None else None
    po_total = float(po.total_value) if po.total_value is not None else None
    total_score = _closeness(inv_total, po_total)

    breakdown = {
        "sku": sku_score,
        "description": desc_score,
        "quantity": qty_score,
        "unit_price": price_score,
        "date_proximity": date_score,
        "total_amount": total_score,
    }
    score = (
        weights.sku * sku_score
        + weights.description * desc_score
        + weights.quantity * qty_score
        + weights.unit_price * price_score
        + weights.date_proximity * date_score
        + weights.total_amount * total_score
    )
    return float(score), breakdown


async def _po_lines(session: AsyncSession, po_number: str) -> list[POLine]:
    stmt = select(POLine).where(POLine.po_number == po_number)
    return list((await session.execute(stmt)).scalars().all())


def _line_dicts(lines: list[POLine]) -> list[dict[str, Any]]:
    return [
        {
            "sku": pl.sku,
            "description": pl.description,
            "ordered_qty": float(pl.ordered_qty),
            "unit_price": float(pl.unit_price),
            "tax_rate": float(pl.tax_rate),
        }
        for pl in lines
    ]


async def _scored_candidates(
    session: AsyncSession,
    invoice: CanonicalInvoice,
    vendor_id: str | None,
    policy: Policy,
) -> list[POCandidate]:
    """Score the vendor's open POs; the exact match is added by the caller."""
    if vendor_id is None:
        return []
    stmt = select(PurchaseOrder).where(
        PurchaseOrder.vendor_id == vendor_id,
        PurchaseOrder.status == "open",
    )
    scored: list[POCandidate] = []
    for po in (await session.execute(stmt)).scalars().all():
        lines = await _po_lines(session, po.po_number)
        score, breakdown = _score_po(invoice, po, lines, policy.po_matching.weights)
        scored.append(POCandidate(po_number=po.po_number, score=score, breakdown=breakdown))
    scored.sort(key=lambda candidate: candidate.score, reverse=True)
    return scored


async def _human_selection(
    session: AsyncSession, invoice_id: str | None, extraction_id: str | None
) -> str | None:
    """Return the PO a human selected for this extraction version, if any."""
    if not invoice_id or not extraction_id:
        return None
    stmt = (
        select(POCandidateRow.po_number)
        .where(
            POCandidateRow.invoice_id == invoice_id,
            POCandidateRow.extraction_id == extraction_id,
            POCandidateRow.selection_basis == "human",
            POCandidateRow.selected.is_(True),
        )
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def _apply_selection(
    session: AsyncSession,
    evidence: POEvidence,
    candidates: list[POCandidate],
    po_number: str,
    basis: str,
) -> None:
    """Mark one candidate as selected and copy the PO header/lines into evidence."""
    po = await session.get(PurchaseOrder, po_number)
    if po is None:
        return
    selected = next((c for c in candidates if c.po_number == po_number), None)
    if selected is None:
        selected = POCandidate(
            po_number=po_number,
            score=1.0,
            breakdown={basis: 1.0},
        )
        candidates.insert(0, selected)
    for candidate in candidates:
        candidate.selected = False
    selected.selected = True
    selected.selection_basis = basis
    selected.rank = 1
    for index, candidate in enumerate(candidates, start=1):
        candidate.rank = index

    evidence.selected_po = po_number
    evidence.selection_basis = basis
    evidence.po_status = po.status
    evidence.po_currency = po.currency
    evidence.po_total_value = po.total_value
    evidence.po_tax_basis = po.tax_basis
    evidence.po_lines = _line_dicts(await _po_lines(session, po_number))


async def gather_po_candidates(
    session: AsyncSession,
    invoice: CanonicalInvoice,
    vendor_id: str | None,
    policy: Policy,
    *,
    invoice_id: str | None = None,
    extraction_id: str | None = None,
) -> POEvidence:
    evidence = POEvidence(po_number_on_invoice=invoice.po_number)
    candidates: list[POCandidate] = []

    exact_po: PurchaseOrder | None = None
    if invoice.po_number:
        exact_po = await session.get(PurchaseOrder, invoice.po_number)
        if exact_po is not None:
            candidates.append(
                POCandidate(
                    po_number=exact_po.po_number,
                    score=1.0,
                    breakdown={"exact": 1.0},
                    rank=1,
                )
            )
            evidence.exact_match = True

    known = {candidate.po_number for candidate in candidates}
    for candidate in await _scored_candidates(session, invoice, vendor_id, policy):
        if candidate.po_number not in known:
            candidates.append(candidate)
            known.add(candidate.po_number)
    candidates.sort(key=lambda candidate: candidate.score, reverse=True)

    human_po = await _human_selection(session, invoice_id, extraction_id)
    if human_po is not None and await session.get(PurchaseOrder, human_po) is None:
        human_po = None

    if human_po is not None:
        # A human choice always wins; the decision engine still re-checks it.
        await _apply_selection(session, evidence, candidates, human_po, "human")
        evidence.exact_match = invoice.po_number == human_po
    elif exact_po is not None:
        await _apply_selection(session, evidence, candidates, exact_po.po_number, "exact")
    elif candidates:
        top = candidates[0]
        min_score = policy.po_matching.min_score
        min_lead = policy.po_matching.min_lead_over_second
        if top.score >= min_score:
            if len(candidates) == 1 or (top.score - candidates[1].score) >= min_lead:
                await _apply_selection(session, evidence, candidates, top.po_number, "inferred")
            else:
                evidence.ambiguous = True
        elif len(candidates) >= 2 and (top.score - candidates[1].score) < min_lead:
            evidence.ambiguous = True

    for index, candidate in enumerate(candidates, start=1):
        candidate.rank = index
    evidence.candidates = candidates
    await _persist(session, invoice_id, extraction_id, candidates)
    return evidence


async def _persist(
    session: AsyncSession,
    invoice_id: str | None,
    extraction_id: str | None,
    cands: list[POCandidate],
) -> None:
    if not invoice_id or not extraction_id:
        return
    await session.execute(
        delete(POCandidateRow).where(
            POCandidateRow.invoice_id == invoice_id,
            POCandidateRow.extraction_id == extraction_id,
        )
    )
    for c in cands:
        row = POCandidateRow(
            invoice_id=invoice_id,
            extraction_id=extraction_id,
            po_number=c.po_number,
            score=Decimal(str(round(c.score, 4))),
            score_breakdown_json=c.breakdown,
            rank=c.rank,
            selected=c.selected,
            selection_basis=c.selection_basis or "inferred",
        )
        session.add(row)
    await session.flush()


__all__ = ["gather_po_candidates"]
