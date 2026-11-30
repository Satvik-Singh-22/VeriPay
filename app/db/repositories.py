"""Database repositories for VeriPay."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.document import DocumentPage as DocumentPageContract
from app.contracts.document import words_to_json
from app.db.models import (
    AuditEvent,
    DocumentPage,
    Extraction,
    FieldEvidence,
    Invoice,
    InvoiceLine,
    PipelineJob,
)


class ExtractionRepository:
    """Repository for immutable Extraction records.

    Updates and deletes are intentionally omitted so extraction versions
    remain append-only.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        invoice_id: str,
        version: int,
        source: str,
        canonical_json: dict[str, Any],
        created_by: str | None = None,
        extraction_id: str | None = None,
    ) -> Extraction:
        """Persist a new extraction version and flush it to the session."""
        extraction = Extraction(
            invoice_id=invoice_id,
            version=version,
            source=source,
            canonical_json=canonical_json,
            created_by=created_by,
        )
        if extraction_id is not None:
            extraction.extraction_id = extraction_id
        self._session.add(extraction)
        await self._session.flush()
        await self._session.refresh(extraction)
        return extraction

    async def get(self, extraction_id: str) -> Extraction | None:
        """Fetch an extraction by its primary key."""
        stmt = select(Extraction).where(Extraction.extraction_id == extraction_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_invoice(self, invoice_id: str) -> list[Extraction]:
        """List all extraction versions for an invoice ordered by version ascending."""
        stmt = (
            select(Extraction)
            .where(Extraction.invoice_id == invoice_id)
            .order_by(Extraction.version.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def latest_for_invoice(self, invoice_id: str) -> Extraction | None:
        """Return the highest-version extraction for an invoice, if any."""
        stmt = (
            select(Extraction)
            .where(Extraction.invoice_id == invoice_id)
            .order_by(Extraction.version.desc())
            .limit(1)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()


class InvoiceRepository:
    """Repository for uploaded invoice records."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        file_path: str,
        file_sha256: str,
        status: str = "received",
        invoice_id: str | None = None,
    ) -> Invoice:
        invoice = Invoice(file_path=file_path, file_sha256=file_sha256, status=status)
        if invoice_id is not None:
            invoice.invoice_id = invoice_id
        self._session.add(invoice)
        await self._session.flush()
        await self._session.refresh(invoice)
        return invoice

    async def get(self, invoice_id: str) -> Invoice | None:
        return await self._session.get(Invoice, invoice_id)

    async def update_status(self, invoice: Invoice, status: str) -> None:
        invoice.status = status
        self._session.add(invoice)
        await self._session.flush()

    async def set_current_extraction(self, invoice: Invoice, extraction_id: str) -> None:
        invoice.current_extraction_id = extraction_id
        self._session.add(invoice)
        await self._session.flush()


class AuditRepository:
    """Append-only audit trail writer and reader."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def append(
        self,
        *,
        invoice_id: str | None,
        stage: str,
        actor: str = "system",
        input_ref: str | None = None,
        result: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> AuditEvent:
        sequence = 1
        if invoice_id is not None:
            stmt = select(func.coalesce(func.max(AuditEvent.sequence), 0)).where(
                AuditEvent.invoice_id == invoice_id
            )
            current = (await self._session.execute(stmt)).scalar_one()
            sequence = int(current) + 1

        event = AuditEvent(
            invoice_id=invoice_id,
            sequence=sequence,
            stage=stage,
            actor=actor,
            input_ref=input_ref,
            result=result,
            detail_json=detail,
        )
        self._session.add(event)
        await self._session.flush()
        await self._session.refresh(event)
        return event

    async def list_for_invoice(self, invoice_id: str) -> list[AuditEvent]:
        stmt = (
            select(AuditEvent)
            .where(AuditEvent.invoice_id == invoice_id)
            .order_by(AuditEvent.sequence.asc(), AuditEvent.ts.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())


class JobRepository:
    """DB-backed pipeline queue."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def enqueue(self, invoice_id: str, stage: str) -> PipelineJob:
        stmt = select(PipelineJob).where(
            PipelineJob.invoice_id == invoice_id,
            PipelineJob.stage == stage,
        )
        existing = (await self._session.execute(stmt)).scalar_one_or_none()
        if existing is not None:
            return existing

        job = PipelineJob(invoice_id=invoice_id, stage=stage, status="pending")
        self._session.add(job)
        await self._session.flush()
        await self._session.refresh(job)
        return job

    async def claim_next(self) -> PipelineJob | None:
        stmt = (
            select(PipelineJob)
            .where(PipelineJob.status == "pending")
            .order_by(PipelineJob.created_at.asc(), PipelineJob.job_id.asc())
            .limit(1)
        )
        bind = self._session.bind
        if bind is not None and bind.dialect.name == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)
        job = (await self._session.execute(stmt)).scalar_one_or_none()
        if job is None:
            return None
        job.status = "running"
        job.attempts += 1
        job.started_at = datetime.now(timezone.utc)
        self._session.add(job)
        await self._session.flush()
        return job

    async def mark_done(self, job: PipelineJob) -> None:
        job.status = "done"
        job.finished_at = datetime.now(timezone.utc)
        self._session.add(job)
        await self._session.flush()

    async def mark_failed(self, job: PipelineJob, error: str) -> None:
        job.status = "failed"
        job.last_error = error
        job.finished_at = datetime.now(timezone.utc)
        self._session.add(job)
        await self._session.flush()

    async def requeue(self, job: PipelineJob) -> None:
        job.status = "pending"
        job.last_error = None
        job.started_at = None
        job.finished_at = None
        self._session.add(job)
        await self._session.flush()

    async def reset_stale_running(self, stale_after_seconds: int = 0) -> int:
        """Return abandoned ``running`` jobs to ``pending`` so a restart resumes them."""
        stmt = select(PipelineJob).where(PipelineJob.status == "running")
        jobs = list((await self._session.execute(stmt)).scalars().all())
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=stale_after_seconds)
        reset = 0
        for job in jobs:
            started = job.started_at
            if started is not None and started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            if started is None or started <= cutoff:
                job.status = "pending"
                job.started_at = None
                self._session.add(job)
                reset += 1
        if reset:
            await self._session.flush()
        return reset

    async def list_for_invoice(self, invoice_id: str) -> list[PipelineJob]:
        stmt = (
            select(PipelineJob)
            .where(PipelineJob.invoice_id == invoice_id)
            .order_by(PipelineJob.created_at.asc(), PipelineJob.job_id.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())


class EvidenceRepository:
    """Write per-field evidence for an extraction version."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_many(
        self,
        extraction_id: str,
        rows: list[dict[str, Any]],
    ) -> list[FieldEvidence]:
        records: list[FieldEvidence] = []
        for row in rows:
            record = FieldEvidence(
                extraction_id=extraction_id,
                field_path=row["field_path"],
                raw_value=row.get("raw_value"),
                normalised_value=row.get("normalised_value"),
                confidence=row["confidence"],
                page=row["page"],
                bbox=row["bbox"],
                method=row["method"],
                source_verified=row["source_verified"],
            )
            self._session.add(record)
            records.append(record)
        await self._session.flush()
        return records


class InvoiceLineRepository:
    """Write line items for an extraction version."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_many(
        self,
        extraction_id: str,
        rows: list[dict[str, Any]],
    ) -> list[InvoiceLine]:
        records: list[InvoiceLine] = []
        for index, row in enumerate(rows):
            record = InvoiceLine(
                extraction_id=extraction_id,
                line_no=index,
                sku=row.get("sku"),
                description=row.get("description"),
                qty=row.get("quantity"),
                unit=row.get("unit"),
                unit_price=row.get("unit_price"),
                tax_rate=row.get("tax_rate"),
                tax_amount=row.get("tax_amount"),
                line_total=row.get("line_total"),
            )
            self._session.add(record)
            records.append(record)
        await self._session.flush()
        return records


class DocumentPageRepository:
    """Persist and load per-page PDF text and geometry."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def upsert_many(
        self, invoice_id: str, pages: list[DocumentPageContract]
    ) -> list[DocumentPage]:
        stmt = select(DocumentPage).where(DocumentPage.invoice_id == invoice_id)
        existing = {
            page.page_number: page
            for page in (await self._session.execute(stmt)).scalars().all()
        }
        stored: list[DocumentPage] = []
        for page in pages:
            row = existing.get(page.page_number)
            if row is None:
                row = DocumentPage(invoice_id=invoice_id, page_number=page.page_number)
                self._session.add(row)
            row.pdf_type = page.page_type
            row.text = page.text
            row.words_json = words_to_json(page.words)
            row.width = page.width
            row.height = page.height
            row.method = page.method
            stored.append(row)

        # A shorter re-extraction must not leave stale trailing pages behind.
        for page_number, row in existing.items():
            if page_number > max((page.page_number for page in pages), default=0):
                await self._session.delete(row)
        await self._session.flush()
        return stored

    async def list_for_invoice(self, invoice_id: str) -> list[DocumentPage]:
        stmt = (
            select(DocumentPage)
            .where(DocumentPage.invoice_id == invoice_id)
            .order_by(DocumentPage.page_number.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())


__all__ = [
    "AuditRepository",
    "DocumentPageRepository",
    "EvidenceRepository",
    "ExtractionRepository",
    "InvoiceLineRepository",
    "InvoiceRepository",
    "JobRepository",
]
