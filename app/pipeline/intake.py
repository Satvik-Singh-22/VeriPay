"""Upload intake: validation, original storage, audit and job enqueue.

The intake stage is deliberately small and synchronous. It either creates an
invoice row plus the first pipeline job, or it rejects the upload, preserves the
original under ``var/rejected`` and records the failure in the audit trail
without creating an invoice row.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories import AuditRepository, InvoiceRepository, JobRepository
from app.ocr.pdf import PdfError, validate_pdf
from app.policy.schema import Policy
from app.storage import sha256_bytes, store_original, store_rejected

FIRST_STAGE = "typed"


class IntakeError(Exception):
    """An upload that cannot be accepted; the original is preserved."""

    def __init__(self, reason_code: str, message: str, *, sha256: str | None = None) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.message = message
        self.sha256 = sha256


@dataclass(frozen=True)
class IntakeResult:
    """A successfully accepted upload."""

    invoice_id: str
    sha256: str
    file_path: Path
    status: str


async def _reject(
    session: AsyncSession,
    *,
    data: bytes,
    reason_code: str,
    message: str,
    sha256: str | None,
    actor: str,
) -> None:
    audit = AuditRepository(session)
    await audit.append(
        invoice_id=None,
        stage="received",
        actor=actor,
        input_ref=f"sha256:{sha256}" if sha256 else None,
        result="rejected",
        detail={
            "reason_code": reason_code,
            "message": message,
            "size_bytes": len(data),
        },
    )


async def receive_invoice(
    session: AsyncSession,
    data: bytes,
    policy: Policy,
    *,
    actor: str = "api",
) -> IntakeResult:
    """Validate and store *data*, returning the new invoice id.

    Raises :class:`IntakeError` for oversized, non-PDF, corrupt or encrypted
    uploads. In that case the original bytes are stored under ``var/rejected``
    and an audit event is written; no invoice row is created. ``actor`` names
    the caller in the audit trail; the uploaded file name is never recorded
    because it can contain invoice content.
    """
    limit_bytes = policy.intake.max_file_mb * 1024 * 1024
    digest = sha256_bytes(data) if data else None

    if not data:
        await _reject(
            session,
            data=data,
            reason_code="INPUT_UNREADABLE_FILE",
            message="uploaded file is empty",
            sha256=digest,
            actor=actor,
        )
        raise IntakeError("INPUT_UNREADABLE_FILE", "uploaded file is empty", sha256=digest)

    if len(data) > limit_bytes:
        store_rejected(data, digest or sha256_bytes(data))
        await _reject(
            session,
            data=data,
            reason_code="INPUT_UNREADABLE_FILE",
            message=f"uploaded file exceeds the {policy.intake.max_file_mb} MB limit",
            sha256=digest,
            actor=actor,
        )
        raise IntakeError(
            "INPUT_UNREADABLE_FILE",
            f"uploaded file exceeds the {policy.intake.max_file_mb} MB limit",
            sha256=digest,
        )

    try:
        validate_pdf(data)
    except PdfError as exc:
        store_rejected(data, digest or sha256_bytes(data))
        await _reject(
            session,
            data=data,
            reason_code="INPUT_UNREADABLE_FILE",
            message=str(exc),
            sha256=digest,
            actor=actor,
        )
        raise IntakeError("INPUT_UNREADABLE_FILE", str(exc), sha256=digest) from exc

    invoice_id = str(uuid.uuid4())
    file_path = store_original(data, invoice_id)

    invoices = InvoiceRepository(session)
    invoice = await invoices.create(
        file_path=str(file_path),
        file_sha256=digest or sha256_bytes(data),
        status="received",
        invoice_id=invoice_id,
    )

    audit = AuditRepository(session)
    await audit.append(
        invoice_id=invoice.invoice_id,
        stage="received",
        actor=actor,
        input_ref=f"sha256:{invoice.file_sha256}",
        result="accepted",
        detail={"size_bytes": len(data), "file_name": None},
    )

    jobs = JobRepository(session)
    await jobs.enqueue(invoice.invoice_id, FIRST_STAGE)

    return IntakeResult(
        invoice_id=invoice.invoice_id,
        sha256=invoice.file_sha256,
        file_path=file_path,
        status=invoice.status,
    )


__all__ = ["FIRST_STAGE", "IntakeError", "IntakeResult", "receive_invoice"]
