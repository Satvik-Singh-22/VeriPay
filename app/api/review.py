"""Review API endpoints (T3.1-T3.3, Spec s10)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import PolicyDep, SessionDep
from app.auth import CurrentUser, ReviewerUser
from app.db.models import Invoice
from app.db.repositories import InvoiceRepository
from app.pipeline.runner import default_ocr_engine, reprocess_from_stage, run_invoice
from app.review.corrections import apply_correction
from app.review.errors import ReviewError
from app.review.listing import list_invoices
from app.review.payload import build_review_payload
from app.review.po_selection import select_po
from app.review.resolution import resolve
from app.storage import read_bytes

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


class ReprocessRequest(BaseModel):
    """Retry the failed stage, or a named stage, of the pipeline."""

    stage: str = "failed"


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


@router.get("/invoices")
async def get_invoices(
    session: SessionDep,
    principal: CurrentUser,
    status: str | None = Query(default=None),
    decision: str | None = Query(default=None),
    vendor: str | None = Query(default=None),
    q: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List invoices with optional status, decision, vendor, text and date filters."""
    del principal
    return await list_invoices(
        session,
        status=status,
        decision=decision,
        vendor=vendor,
        q=q,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
    )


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
) -> Response:
    """Serve the original PDF inline (decrypting it when configured)."""
    del principal
    invoice = await _invoice_or_404(session, invoice_id)
    return Response(
        content=read_bytes(Path(invoice.file_path)),
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{invoice_id}.pdf"'},
    )


@router.post("/invoices/{invoice_id}/reprocess")
async def reprocess_invoice(
    invoice_id: str,
    request: ReprocessRequest,
    session: SessionDep,
    policy: PolicyDep,
    principal: ReviewerUser,
) -> dict[str, Any]:
    """Retry the failed stage (or a named stage) and drain the queue."""
    invoice = await _invoice_or_404(session, invoice_id)
    try:
        from_stage = await reprocess_from_stage(
            session, invoice.invoice_id, request.stage, actor=principal.user_id
        )
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=400,
            detail={"error": str(exc), "reason_code": "REPROCESS_INVALID_STAGE"},
        ) from exc

    outcomes = await run_invoice(
        session, invoice.invoice_id, policy, ocr_engine=default_ocr_engine()
    )
    await session.commit()
    payload = await build_review_payload(session, invoice, policy)
    payload["reprocess"] = {
        "from_stage": from_stage,
        "outcomes": [
            {
                "stage": outcome.stage,
                "status": outcome.status,
                "job_id": outcome.job_id,
            }
            for outcome in outcomes
        ],
    }
    return payload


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
