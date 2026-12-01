"""Human PO selection (T3.3).

A human may pick a PO that scoring did not select, but never a PO that is not
in the reference table (hard rule 4). The choice is persisted on the extraction
version and the decision engine re-checks it under the normal rules.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Invoice, PurchaseOrder, ReviewAction
from app.db.models import POCandidate as POCandidateRow
from app.db.repositories import AuditRepository, ExtractionRepository
from app.policy.schema import Policy
from app.review.decision_service import DecisionRecord, rerun_decision
from app.review.errors import ConflictError, NotFoundError, ReviewValidationError

_TERMINAL_STATUSES = {"approved", "rejected"}


async def select_po(
    session: AsyncSession,
    invoice: Invoice,
    policy: Policy,
    *,
    po_number: str,
    reason: str,
    actor: str,
) -> DecisionRecord:
    """Record a human PO choice and re-run the decision against it."""
    if invoice.status in _TERMINAL_STATUSES:
        raise ConflictError("a resolved invoice can no longer change its PO")
    if not reason or not reason.strip():
        raise ReviewValidationError("a reason is required for a PO selection")
    if not po_number or not po_number.strip():
        raise ReviewValidationError("a PO number is required")

    po = await session.get(PurchaseOrder, po_number)
    if po is None:
        raise NotFoundError(f"purchase order {po_number} does not exist")

    extraction = await ExtractionRepository(session).latest_for_invoice(invoice.invoice_id)
    if extraction is None:
        raise ConflictError("invoice has no extraction to attach a PO to")

    stmt = select(POCandidateRow).where(
        POCandidateRow.invoice_id == invoice.invoice_id,
        POCandidateRow.extraction_id == extraction.extraction_id,
    )
    rows = list((await session.execute(stmt)).scalars().all())
    previous = next((row for row in rows if row.selected), None)
    previous_po = previous.po_number if previous is not None else None
    previous_basis = previous.selection_basis if previous is not None else None

    for row in rows:
        row.selected = False

    target = next((row for row in rows if row.po_number == po_number), None)
    if target is None:
        target = POCandidateRow(
            invoice_id=invoice.invoice_id,
            extraction_id=extraction.extraction_id,
            po_number=po_number,
            score=Decimal("1.0000"),
            score_breakdown_json={"human": 1.0},
            rank=1,
            selected=True,
            selection_basis="human",
        )
        session.add(target)
        ordered = [target, *rows]
    else:
        target.selected = True
        target.selection_basis = "human"
        target.score = Decimal("1.0000")
        target.score_breakdown_json = {"human": 1.0}
        ordered = [target, *(row for row in rows if row is not target)]
    for index, row in enumerate(ordered, start=1):
        row.rank = index
    await session.flush()

    session.add(
        ReviewAction(
            invoice_id=invoice.invoice_id,
            reviewer_id=actor,
            action="select_po",
            before_json={"po_number": previous_po, "selection_basis": previous_basis},
            after_json={"po_number": po_number, "selection_basis": "human"},
            reason=reason.strip(),
        )
    )
    await session.flush()
    await AuditRepository(session).append(
        invoice_id=invoice.invoice_id,
        stage="select_po",
        actor=actor,
        input_ref=extraction.extraction_id,
        result="ok",
        detail={"po_number": po_number, "previous_po": previous_po},
    )

    return await rerun_decision(
        session,
        invoice,
        policy,
        actor=actor,
        audit_stage="decided",
        audit_detail={"trigger": "select_po"},
    )


__all__ = ["select_po"]
