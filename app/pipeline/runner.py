"""Database-backed pipeline runner.

Each job is processed in its own transaction. The stage body runs inside a
savepoint, so a failure rolls back partial writes while the job row can still be
marked failed. A completed stage enqueues the next one; restarting a worker
resumes from the first pending stage.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Invoice, PipelineJob
from app.db.repositories import AuditRepository, InvoiceRepository, JobRepository
from app.db.session import settings
from app.ocr.base import OcrEngine
from app.ocr.tesseract import TesseractOcrEngine
from app.pipeline.stages import StageResult, next_stage, run_stage
from app.policy.schema import Policy


@dataclass(frozen=True)
class JobOutcome:
    """Result of processing one job."""

    job_id: str
    invoice_id: str
    stage: str
    status: str
    detail: dict[str, object] | None = None


def default_ocr_engine() -> OcrEngine:
    """Build the configured OCR engine."""
    return TesseractOcrEngine(tessdata_dir=Path(settings.tessdata_dir))


async def _audit_failure(
    session: AsyncSession,
    invoice_id: str,
    stage: str,
    error_type: str,
) -> None:
    await AuditRepository(session).append(
        invoice_id=invoice_id,
        stage=stage,
        actor="system",
        result="failed",
        detail={"reason_code": "EXTRACTION_FAILED", "error_type": error_type},
    )


async def _process_job(
    session: AsyncSession,
    job: PipelineJob,
    policy: Policy,
    *,
    ocr_engine: OcrEngine | None,
) -> JobOutcome:
    jobs = JobRepository(session)
    if job.status == "done":
        return JobOutcome(job.job_id, job.invoice_id, job.stage, "skipped")

    if job.status == "pending":
        job = await _claim(session, job)

    invoice = await InvoiceRepository(session).get(job.invoice_id)
    if invoice is None:
        await jobs.mark_failed(job, "invoice_missing")
        await session.commit()
        return JobOutcome(job.job_id, job.invoice_id, job.stage, "failed")

    result: StageResult | None = None
    try:
        async with session.begin_nested():
            result = await run_stage(
                session,
                invoice,
                job.stage,
                policy,
                ocr_engine=ocr_engine,
            )
    except Exception as exc:  # noqa: BLE001 - every stage failure is recorded
        error_type = type(exc).__name__
        await jobs.mark_failed(job, "EXTRACTION_FAILED")
        await _audit_failure(session, job.invoice_id, job.stage, error_type)
        await session.commit()
        return JobOutcome(job.job_id, job.invoice_id, job.stage, "failed")

    await jobs.mark_done(job)
    following = next_stage(job.stage)
    if following is not None:
        await jobs.enqueue(job.invoice_id, following)
    await session.commit()
    return JobOutcome(
        job.job_id,
        job.invoice_id,
        job.stage,
        "done",
        None if result is None else result.detail,
    )


async def _claim(session: AsyncSession, job: PipelineJob) -> PipelineJob:
    """Claim a specific pending job (used by :func:`run_invoice`)."""
    from datetime import datetime, timezone

    job.status = "running"
    job.attempts += 1
    job.started_at = datetime.now(timezone.utc)
    session.add(job)
    await session.flush()
    return job


async def run_once(
    session: AsyncSession,
    policy: Policy,
    *,
    ocr_engine: OcrEngine | None = None,
) -> JobOutcome | None:
    """Claim and process a single pending job, or return ``None``."""
    jobs = JobRepository(session)
    await jobs.reset_stale_running(stale_after_seconds=0)
    job = await jobs.claim_next()
    if job is None:
        await session.commit()
        return None
    return await _process_job(session, job, policy, ocr_engine=ocr_engine)


def _stage_order(job: PipelineJob) -> int:
    from app.pipeline.stages import STAGES

    try:
        return STAGES.index(job.stage)
    except ValueError:
        return len(STAGES)


async def run_invoice(
    session: AsyncSession,
    invoice_id: str,
    policy: Policy,
    *,
    ocr_engine: OcrEngine | None = None,
) -> list[JobOutcome]:
    """Run every pending stage for one invoice in pipeline order."""
    jobs = JobRepository(session)
    await jobs.reset_stale_running(stale_after_seconds=0)
    outcomes: list[JobOutcome] = []
    while True:
        pending = sorted(
            (job for job in await jobs.list_for_invoice(invoice_id) if job.status != "done"),
            key=_stage_order,
        )
        if not pending:
            break
        outcome = await _process_job(session, pending[0], policy, ocr_engine=ocr_engine)
        outcomes.append(outcome)
        if outcome.status == "failed":
            break
    return outcomes


async def run_all(
    session: AsyncSession,
    policy: Policy,
    *,
    ocr_engine: OcrEngine | None = None,
    limit: int | None = None,
) -> list[JobOutcome]:
    """Drain the pending queue, optionally stopping after *limit* jobs."""
    processed: list[JobOutcome] = []
    while limit is None or len(processed) < limit:
        outcome = await run_once(session, policy, ocr_engine=ocr_engine)
        if outcome is None:
            break
        processed.append(outcome)
    return processed


async def current_status(session: AsyncSession, invoice_id: str) -> str | None:
    """Return the persisted invoice status, if the invoice exists."""
    invoice: Invoice | None = await InvoiceRepository(session).get(invoice_id)
    return None if invoice is None else invoice.status


__all__ = [
    "JobOutcome",
    "current_status",
    "default_ocr_engine",
    "run_all",
    "run_invoice",
    "run_once",
]
