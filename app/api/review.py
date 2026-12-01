"""Review API endpoints (T3.1-T3.3, Spec s10)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import PolicyDep, SessionDep
from app.auth import CurrentUser, ReviewerUser
from app.db.models import Invoice
from app.db.repositories import InvoiceRepository
from app.review.corrections import apply_correction
from app.review.errors import ReviewError
from app.review.payload import build_review_payload
from app.review.po_selection import select_po
from app.review.resolution import resolve

router = APIRouter(tags=["review"])


class CorrectionRequest(BaseModel):
    """Field corrections with a mandatory reason."""

    changes: dict[str, Any] = Field(min_length=1)
    reason: str = Field(min_length=1)


class SelectPORequest(BaseModel):
    """Human PO selection with a mandatory reason."""

    po_number: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class ResolutionRequest(BaseModel):
    """Approve, reject or request information."""

    action: str = Field(pattern="^(approve|reject|request_info)$")
    reason: str = Field(min_length=1)
    override: bool = False


def _http_error(exc: ReviewError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"error": exc.message, "reason_code": exc.reason_code},
    )


async def _invoice_or_404(session: AsyncSession, invoice_id: str) -> Invoice:
    invoice = await InvoiceRepository(session).get(invoice_id)
    if invoice is None:
        raise HTTPException(status_code=404, detail="invoice not found")
    return invoice


@router.get("/invoices/{invoice_id}")
async def get_invoice(
    invoice_id: str,
    session: SessionDep,
    policy: PolicyDep,
    principal: CurrentUser,
) -> dict[str, Any]:
    """Full result: fields, lines, evidence, candidates, validation and decision."""
    invoice = await _invoice_or_404(session, invoice_id)
    return await build_review_payload(session, invoice, policy)


@router.get("/invoices/{invoice_id}/file")
async def get_invoice_file(
    invoice_id: str,
    session: SessionDep,
    principal: CurrentUser,
) -> FileResponse:
    """Serve the original PDF inline."""
    invoice = await _invoice_or_404(session, invoice_id)
    return FileResponse(
        invoice.file_path,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{invoice_id}.pdf"'},
    )


@router.post("/invoices/{invoice_id}/corrections")
async def correct_invoice(
    invoice_id: str,
    request: CorrectionRequest,
    session: SessionDep,
    policy: PolicyDep,
    principal: ReviewerUser,
) -> dict[str, Any]:
    """Create a new human-correction extraction version and re-run the decision."""
    invoice = await _invoice_or_404(session, invoice_id)
    try:
        await apply_correction(
            session,
            invoice,
            policy,
            changes=request.changes,
            reason=request.reason,
            actor=principal.user_id,
        )
    except ReviewError as exc:
        await session.rollback()
        raise _http_error(exc) from exc
    await session.commit()
    return await build_review_payload(session, invoice, policy)


@router.post("/invoices/{invoice_id}/select-po")
async def select_invoice_po(
    invoice_id: str,
    request: SelectPORequest,
    session: SessionDep,
    policy: PolicyDep,
    principal: ReviewerUser,
) -> dict[str, Any]:
    """Record a human PO selection and re-run the decision against it."""
    invoice = await _invoice_or_404(session, invoice_id)
    try:
        await select_po(
            session,
            invoice,
            policy,
            po_number=request.po_number,
            reason=request.reason,
            actor=principal.user_id,
        )
    except ReviewError as exc:
        await session.rollback()
        raise _http_error(exc) from exc
    await session.commit()
    return await build_review_payload(session, invoice, policy)


@router.post("/invoices/{invoice_id}/resolution")
async def resolve_invoice(
    invoice_id: str,
    request: ResolutionRequest,
    session: SessionDep,
    policy: PolicyDep,
    principal: ReviewerUser,
) -> dict[str, Any]:
    """Approve, reject or request information under role and amount authority."""
    invoice = await _invoice_or_404(session, invoice_id)
    try:
        outcome = await resolve(
            session,
            invoice,
            policy,
            action=request.action,
            reason=request.reason,
            actor=principal.user_id,
            role=principal.role,
            override=request.override,
        )
    except ReviewError as exc:
        await session.rollback()
        raise _http_error(exc) from exc
    await session.commit()
    payload = await build_review_payload(session, invoice, policy)
    payload["resolution"] = {
        "status": outcome.status,
        "decision": outcome.decision,
        "action": outcome.action,
        "requires_second_approver": outcome.requires_second_approver,
    }
    return payload


__all__ = ["router"]
