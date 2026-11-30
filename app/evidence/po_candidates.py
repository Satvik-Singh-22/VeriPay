"""PO candidate search and scoring (T2.2)."""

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

    # Exact match first.
    if invoice.po_number:
        po = await session.get(PurchaseOrder, invoice.po_number)
        if po is not None:
            evidence.exact_match = True
            evidence.selected_po = po.po_number
            evidence.selection_basis = "exact"
            evidence.po_status = po.status
            evidence.po_currency = po.currency
            evidence.po_total_value = po.total_value
            evidence.po_tax_basis = po.tax_basis
            lstmt = select(POLine).where(POLine.po_number == po.po_number)
            lines = list((await session.execute(lstmt)).scalars().all())
            evidence.po_lines = [
                {
                    "sku": pl.sku,
                    "description": pl.description,
                    "ordered_qty": float(pl.ordered_qty),
                    "unit_price": float(pl.unit_price),
                    "tax_rate": float(pl.tax_rate),
                }
                for pl in lines
            ]
            if vendor_id is not None and po.vendor_id != vendor_id:
                evidence.vendor_mismatch = True
            cand = POCandidate(
                po_number=po.po_number,
                score=1.0,
                breakdown={"exact": 1.0},
                rank=1,
                selected=True,
                selection_basis="exact",
            )
            evidence.candidates = [cand]
            await _persist(session, invoice_id, extraction_id, evidence.candidates)
            return evidence

    if vendor_id is None:
        await _persist(session, invoice_id, extraction_id, [])
        return evidence

    # Vendor's open POs.
    stmt = select(PurchaseOrder).where(PurchaseOrder.vendor_id == vendor_id)
    pos = list((await session.execute(stmt)).scalars().all())
    open_pos = [p for p in pos if p.status == "open"]
    # If no open, still consider all? Spec says open POs. Use open only.
    candidates_list: list[tuple[PurchaseOrder, float, dict[str, float]]] = []
    for po in open_pos:
        lstmt = select(POLine).where(POLine.po_number == po.po_number)
        lines = list((await session.execute(lstmt)).scalars().all())
        score, breakdown = _score_po(invoice, po, lines, policy.po_matching.weights)
        candidates_list.append((po, score, breakdown))

    candidates_list.sort(key=lambda x: x[1], reverse=True)

    po_candidates: list[POCandidate] = []
    for idx, (po, score, breakdown) in enumerate(candidates_list, start=1):
        po_candidates.append(
            POCandidate(
                po_number=po.po_number,
                score=score,
                breakdown=breakdown,
                rank=idx,
                selected=False,
                selection_basis=None,
            )
        )

    # Auto-selection rule.
    if po_candidates:
        top = po_candidates[0]
        min_score = policy.po_matching.min_score
        min_lead = policy.po_matching.min_lead_over_second
        if top.score >= min_score:
            if len(po_candidates) == 1 or (top.score - po_candidates[1].score) >= min_lead:
                top.selected = True
                top.selection_basis = "inferred"
                evidence.selected_po = top.po_number
                evidence.selection_basis = "inferred"
                # fill po details from selected
                selected_po_obj = next(
                    p for p, _, _ in candidates_list if p.po_number == top.po_number
                )
                evidence.po_status = selected_po_obj.status
                evidence.po_currency = selected_po_obj.currency
                evidence.po_total_value = selected_po_obj.total_value
                evidence.po_tax_basis = selected_po_obj.tax_basis
                lstmt = select(POLine).where(POLine.po_number == selected_po_obj.po_number)
                lines = list((await session.execute(lstmt)).scalars().all())
                evidence.po_lines = [
                    {
                        "sku": pl.sku,
                        "description": pl.description,
                        "ordered_qty": float(pl.ordered_qty),
                        "unit_price": float(pl.unit_price),
                        "tax_rate": float(pl.tax_rate),
                    }
                    for pl in lines
                ]
                if vendor_id is not None and selected_po_obj.vendor_id != vendor_id:
                    evidence.vendor_mismatch = True
            else:
                evidence.ambiguous = True
        else:
            # no auto-select
            pass

    if not evidence.selected_po and po_candidates:
        evidence.ambiguous = evidence.ambiguous or (
            len(po_candidates) >= 2
            and (po_candidates[0].score - po_candidates[1].score)
            < policy.po_matching.min_lead_over_second
        )
        # set po details from top candidate optionally
        pass

    evidence.candidates = po_candidates
    await _persist(session, invoice_id, extraction_id, po_candidates)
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
