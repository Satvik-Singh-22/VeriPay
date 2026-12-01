"""FastAPI application: ingestion endpoints for M1."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from pydantic import BaseModel

from app.api.deps import PolicyDep, SessionDep, policy_dependency
from app.api.review import router as review_router
from app.api.ui import router as ui_router
from app.db.repositories import AuditRepository, InvoiceRepository
from app.pipeline.intake import IntakeError, receive_invoice

__all__ = ["app", "policy_dependency"]


app = FastAPI(title="VeriPay Invoice Processing")
app.include_router(review_router)
app.include_router(ui_router)


class UploadResponse(BaseModel):
    """Response returned when an upload is accepted."""

    invoice_id: str
    status: str
    sha256: str


class AuditEventResponse(BaseModel):
    """One audit trail entry."""

    event_id: str
    sequence: int
    timestamp: str
    stage: str
    actor: str
    result: str | None
    detail: dict[str, Any] | None


class AuditResponse(BaseModel):
    """Chronological audit trail for one invoice."""

    invoice_id: str
    events: list[AuditEventResponse]


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/invoices", status_code=202, response_model=UploadResponse)
async def upload_invoice(
    session: SessionDep,
    policy: PolicyDep,
    file: Annotated[UploadFile, File(...)],
) -> UploadResponse:
    """Accept a PDF invoice, preserve it and enqueue the first pipeline stage."""
    data = await file.read()
    try:
        result = await receive_invoice(session, data, policy)
    except IntakeError as exc:
        await session.commit()
        status_code = 413 if "exceeds" in exc.message else 415
        raise HTTPException(
            status_code=status_code,
            detail={"error": exc.message, "reason_code": exc.reason_code},
        ) from exc

    await session.commit()
    return UploadResponse(
        invoice_id=result.invoice_id,
        status=result.status,
        sha256=result.sha256,
    )


@app.get("/invoices/{invoice_id}/audit", response_model=AuditResponse)
async def get_audit(invoice_id: str, session: SessionDep) -> AuditResponse:
    """Return the ordered audit trail for an invoice."""
    invoice = await InvoiceRepository(session).get(invoice_id)
    if invoice is None:
        raise HTTPException(status_code=404, detail="invoice not found")

    events = await AuditRepository(session).list_for_invoice(invoice_id)
    return AuditResponse(
        invoice_id=invoice_id,
        events=[
            AuditEventResponse(
                event_id=event.event_id,
                sequence=event.sequence,
                timestamp=event.ts.isoformat(),
                stage=event.stage,
                actor=event.actor,
                result=event.result,
                detail=event.detail_json,
            )
            for event in events
        ],
    )
