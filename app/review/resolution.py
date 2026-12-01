"""Review resolution: approve, reject or request information (T3.3).

Resolution never releases a payment. It records a human decision under the
policy's role, amount-authority and self-approval rules and moves the
reservation ledger accordingly.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import DecisionRun, Invoice, ReviewAction
from app.db.repositories import AuditRepository, ExtractionRepository, InvoiceRepository
from app.evidence.reservations import convert_for_invoice, release_for_invoice
from app.policy.schema import Policy
from app.review.errors import ConflictError, ForbiddenError, ReviewValidationError

ResolutionAction = Literal["approve", "reject", "request_info"]

_VALID_ACTIONS: frozenset[str] = frozenset({"approve", "reject", "request_info"})
_TERMINAL_STATUSES = {"approved", "rejected"}
_CHANGE_ACTIONS = {"correct_field", "select_po"}


@dataclass(frozen=True)
class ResolutionOutcome:
    """Result of a resolution request."""

    status: str
    decision: str
    action: str
    requires_second_approver: bool


async def resolve(
    session: AsyncSession,
    invoice: Invoice,
    policy: Policy,
    *,
    action: str,
    reason: str,
    actor: str,
    role: str,
    override: bool = False,
) -> ResolutionOutcome:
    """Apply a reviewer/approver resolution to an invoice."""
    if action not in _VALID_ACTIONS:
        raise ReviewValidationError(f"unknown resolution action {action!r}")
    if not reason or not reason.strip():
        raise ReviewValidationError("a reason is required for a resolution")
    if invoice.status in _TERMINAL_STATUSES:
        raise ConflictError("invoice is already resolved")

    run = await _latest_run(session, invoice.invoice_id)
    decision = run.decision if run is not None else "NEEDS_REVIEW"
    previous_status = invoice.status

    if action == "approve":
        if role != "approver":
            raise ForbiddenError("only an approver may approve an invoice")
        await _guard_self_approval(session, invoice.invoice_id, actor)
        if decision == "REJECTED" and not override:
            raise ConflictError(
                "approving a rejected invoice requires an explicit override",
                reason_code="OVERRIDE_REQUIRED",
            )

    requires_second = False
    new_status: str
    if action == "reject":
        new_status = "rejected"
        await release_for_invoice(session, invoice.invoice_id, reason="rejected")
    elif action == "request_info":
        new_status = "in_review"
    else:
        amount = await _grand_total(session, invoice)
        threshold = policy.approval.second_approver_threshold
        requires_second = amount >= threshold
        if requires_second:
            if await _has_approved(session, invoice.invoice_id, actor):
                raise ConflictError(
                    "this invoice already has your approval; a second distinct "
                    "approver is required",
                    reason_code="SECOND_APPROVER_REQUIRED",
                )
            if await _other_approver(session, invoice.invoice_id, actor):
                new_status = "approved"
                await convert_for_invoice(session, invoice.invoice_id, "active")
            else:
                new_status = "in_review"
        else:
            new_status = "approved"
            await convert_for_invoice(session, invoice.invoice_id, "active")

    await InvoiceRepository(session).update_status(invoice, new_status)

    session.add(
        ReviewAction(
            invoice_id=invoice.invoice_id,
            reviewer_id=actor,
            action=action,
            before_json={"status": previous_status, "decision": decision},
            after_json={
                "status": new_status,
                "decision": decision,
                "override": override,
                "second_approver_required": requires_second,
            },
            reason=reason.strip(),
        )
    )
    await session.flush()
    await AuditRepository(session).append(
        invoice_id=invoice.invoice_id,
        stage="resolution",
        actor=actor,
        input_ref=run.decision_run_id if run is not None else None,
        result=action,
        detail={
            "action": action,
            "decision": decision,
            "status": new_status,
            "override": override,
            "second_approver_required": requires_second,
        },
    )
    return ResolutionOutcome(
        status=new_status,
        decision=decision,
        action=action,
        requires_second_approver=requires_second and new_status != "approved",
    )


async def _latest_run(session: AsyncSession, invoice_id: str) -> DecisionRun | None:
    stmt = (
        select(DecisionRun)
        .where(DecisionRun.invoice_id == invoice_id)
        .order_by(DecisionRun.created_at.desc(), DecisionRun.decision_run_id.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def _grand_total(session: AsyncSession, invoice: Invoice) -> Decimal:
    extraction = await ExtractionRepository(session).latest_for_invoice(invoice.invoice_id)
    if extraction is None:
        return Decimal(0)
    value = extraction.canonical_json.get("grand_total")
    if value is None:
        return Decimal(0)
    return Decimal(str(value))


async def _guard_self_approval(
    session: AsyncSession, invoice_id: str, actor: str
) -> None:
    """A reviewer who changed the invoice may not approve it."""
    stmt = select(ReviewAction.action_id).where(
        ReviewAction.invoice_id == invoice_id,
        ReviewAction.reviewer_id == actor,
        ReviewAction.action.in_(sorted(_CHANGE_ACTIONS)),
    )
    if (await session.execute(stmt)).first() is not None:
        raise ForbiddenError(
            "a reviewer who corrected or re-selected the PO cannot approve the invoice"
        )


async def _has_approved(session: AsyncSession, invoice_id: str, actor: str) -> bool:
    stmt = select(ReviewAction.action_id).where(
        ReviewAction.invoice_id == invoice_id,
        ReviewAction.reviewer_id == actor,
        ReviewAction.action == "approve",
    )
    return (await session.execute(stmt)).first() is not None


async def _other_approver(session: AsyncSession, invoice_id: str, actor: str) -> bool:
    stmt = select(ReviewAction.action_id).where(
        ReviewAction.invoice_id == invoice_id,
        ReviewAction.reviewer_id != actor,
        ReviewAction.action == "approve",
    )
    return (await session.execute(stmt)).first() is not None


__all__ = ["ResolutionOutcome", "resolve"]
