"""Idempotent pipeline stages for ingestion and extraction (Spec s6.2).

Every stage reads its inputs from the database, writes its outputs and an audit
event, and can be re-run safely. A failed stage rolls back to its savepoint, so
the invoice is never left with half-written results.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.document import DocumentPage as DocumentPageContract
from app.contracts.document import group_words_into_lines, words_from_json
from app.contracts.evidence import Evidence
from app.contracts.invoice import CanonicalInvoice
from app.db.models import DecisionRun, DocumentPage, Invoice, ValidationResult
from app.db.repositories import (
    AuditRepository,
    DocumentPageRepository,
    EvidenceRepository,
    ExtractionRepository,
    InvoiceLineRepository,
    InvoiceRepository,
)
from app.decision import decide
from app.decision.explanation import attach_explanation
from app.evidence.duplicates import gather_duplicates
from app.evidence.po_candidates import gather_po_candidates
from app.evidence.reservations import compute_remaining, reserve
from app.evidence.vendors import gather_vendor_evidence
from app.extraction.extract import extract_invoice
from app.extraction.result import ExtractionDraft
from app.ocr.base import OcrEngine
from app.ocr.pdf import extract_pdf
from app.ocr.tesseract import TesseractOcrEngine
from app.policy.schema import Policy
from app.storage import read_bytes
from app.validation.fields import ValidationFinding, validate_invoice

STAGES: tuple[str, ...] = (
    "typed",
    "text_extracted",
    "fields_extracted",
    "normalised",
    "evidence_gathered",
    "decided",
)

_NEXT_STAGE: dict[str, str | None] = {
    "typed": "text_extracted",
    "text_extracted": "fields_extracted",
    "fields_extracted": "normalised",
    "normalised": "evidence_gathered",
    "evidence_gathered": "decided",
    "decided": None,
}


class StageError(RuntimeError):
    """A pipeline stage failed for a reason recorded in the audit trail."""

    def __init__(self, stage: str, message: str) -> None:
        super().__init__(message)
        self.stage = stage
        self.message = message


@dataclass(frozen=True)
class StageResult:
    """Outcome of one stage, used by the runner and tests."""

    stage: str
    invoice_id: str
    status: str
    detail: dict[str, Any]


def next_stage(stage: str) -> str | None:
    """Return the stage that follows *stage*."""
    return _NEXT_STAGE.get(stage)


def default_ocr_engine() -> OcrEngine:
    """Build the configured Tesseract OCR engine."""
    from app.db.session import settings

    return TesseractOcrEngine(tessdata_dir=settings.tessdata_dir)


def pages_from_rows(rows: list[DocumentPage]) -> list[DocumentPageContract]:
    """Rebuild page contracts from stored rows."""
    pages: list[DocumentPageContract] = []
    for row in rows:
        words = words_from_json(list(row.words_json), row.page_number)
        pages.append(
            DocumentPageContract(
                page_number=row.page_number,
                page_type="text" if row.pdf_type == "text" else "scanned",
                text=row.text,
                width=row.width,
                height=row.height,
                method=row.method,
                words=words,
                lines=group_words_into_lines(words),
            )
        )
    return pages


async def _set_status(
    session: AsyncSession,
    invoice: Invoice,
    status: str,
) -> None:
    await InvoiceRepository(session).update_status(invoice, status)


async def _audit(
    session: AsyncSession,
    invoice: Invoice,
    *,
    stage: str,
    result: str,
    detail: dict[str, Any] | None = None,
) -> None:
    await AuditRepository(session).append(
        invoice_id=invoice.invoice_id,
        stage=stage,
        actor="system",
        input_ref=invoice.current_extraction_id,
        result=result,
        detail=detail,
    )


async def run_typed(
    session: AsyncSession,
    invoice: Invoice,
    policy: Policy,
    *,
    ocr_engine: OcrEngine | None = None,
) -> StageResult:
    """Validate the PDF and classify its pages without running OCR."""
    data = read_bytes(Path(invoice.file_path))
    try:
        extraction = extract_pdf(data, policy.document_processing)
    except Exception as exc:
        raise StageError("typed", str(exc)) from exc

    invoice.pdf_type = extraction.pdf_type
    await DocumentPageRepository(session).upsert_many(invoice.invoice_id, extraction.pages)
    await _set_status(session, invoice, "typed")
    detail = {
        "pdf_type": extraction.pdf_type,
        "page_count": len(extraction.pages),
        "page_types": [page.page_type for page in extraction.pages],
    }
    await _audit(session, invoice, stage="typed", result="ok", detail=detail)
    return StageResult("typed", invoice.invoice_id, "typed", detail)


async def run_text_extracted(
    session: AsyncSession,
    invoice: Invoice,
    policy: Policy,
    *,
    ocr_engine: OcrEngine | None = None,
) -> StageResult:
    """Extract native text and run OCR only on pages without a usable text layer."""
    engine = ocr_engine if ocr_engine is not None else default_ocr_engine()
    data = read_bytes(Path(invoice.file_path))
    try:
        extraction = extract_pdf(data, policy.document_processing, ocr_engine=engine)
    except Exception as exc:
        raise StageError("text_extracted", str(exc)) from exc

    invoice.pdf_type = extraction.pdf_type
    await DocumentPageRepository(session).upsert_many(invoice.invoice_id, extraction.pages)
    await _set_status(session, invoice, "text_extracted")

    ocr_pages = [page.page_number for page in extraction.pages if page.page_type == "scanned"]
    detail = {
        "pdf_type": extraction.pdf_type,
        "page_count": len(extraction.pages),
        "ocr_pages": ocr_pages,
        "ocr_engine": engine.method if ocr_pages else None,
    }
    await _audit(session, invoice, stage="text_extracted", result="ok", detail=detail)
    return StageResult("text_extracted", invoice.invoice_id, "text_extracted", detail)


def _evidence_rows(draft: ExtractionDraft) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path, match in draft.fields.items():
        value = match.value
        rows.append(
            {
                "field_path": path,
                "raw_value": match.raw or None,
                "normalised_value": None if value is None else str(value),
                "confidence": float(match.confidence),
                "page": max(int(match.page), 1),
                "bbox": [float(coordinate) for coordinate in match.bbox],
                "method": match.method,
                "source_verified": bool(match.source_verified),
            }
        )
    return rows


def _line_rows(invoice: CanonicalInvoice) -> list[dict[str, Any]]:
    return [line.model_dump() for line in invoice.line_items]


async def run_fields_extracted(
    session: AsyncSession,
    invoice: Invoice,
    policy: Policy,
    *,
    ocr_engine: OcrEngine | None = None,
) -> StageResult:
    """Map page text to the canonical schema and persist a new extraction version."""
    rows = await DocumentPageRepository(session).list_for_invoice(invoice.invoice_id)
    pages = pages_from_rows(rows)
    if not pages:
        raise StageError("fields_extracted", "no document pages are stored")

    draft = extract_invoice(pages, policy)
    invoice_json = draft.invoice.model_dump(mode="json")

    extractions = ExtractionRepository(session)
    existing = await extractions.list_for_invoice(invoice.invoice_id)
    version = (existing[-1].version + 1) if existing else 1
    record = await extractions.create(
        invoice_id=invoice.invoice_id,
        version=version,
        source="machine",
        canonical_json=invoice_json,
    )
    await EvidenceRepository(session).create_many(record.extraction_id, _evidence_rows(draft))
    await InvoiceLineRepository(session).create_many(
        record.extraction_id, _line_rows(draft.invoice)
    )
    await InvoiceRepository(session).set_current_extraction(invoice, record.extraction_id)
    await _set_status(session, invoice, "fields_extracted")

    detail = {
        "extraction_id": record.extraction_id,
        "extraction_version": version,
        "fields": len(draft.fields),
        "line_items": len(draft.invoice.line_items),
        "unverified_fields": sorted(
            path
            for path, match in draft.fields.items()
            if match.value is not None and not match.source_verified
        ),
    }
    await _audit(session, invoice, stage="fields_extracted", result="ok", detail=detail)
    return StageResult("fields_extracted", invoice.invoice_id, "fields_extracted", detail)


def _finding_summary(findings: list[ValidationFinding]) -> list[dict[str, Any]]:
    # Audit events record rule ids and reason codes, never field contents.
    return [
        {
            "rule_id": finding.rule_id,
            "status": finding.status,
            "reason_code": finding.reason_code,
        }
        for finding in findings
    ]


async def run_normalised(
    session: AsyncSession,
    invoice: Invoice,
    policy: Policy,
    *,
    ocr_engine: OcrEngine | None = None,
) -> StageResult:
    """Validate the canonical extraction and record the findings."""
    del ocr_engine  # the normalised stage is text-only
    if invoice.current_extraction_id is None:
        raise StageError("normalised", "no current extraction")
    record = await ExtractionRepository(session).get(invoice.current_extraction_id)
    if record is None:
        raise StageError("normalised", "current extraction is missing")

    canonical = CanonicalInvoice.model_validate(record.canonical_json)
    findings = validate_invoice(canonical, policy)
    failed = [finding for finding in findings if finding.status == "failed"]

    await _set_status(session, invoice, "normalised")
    detail = {
        "extraction_id": record.extraction_id,
        "failed": len(failed),
        "findings": _finding_summary(findings),
    }
    await _audit(session, invoice, stage="normalised", result="ok", detail=detail)
    return StageResult("normalised", invoice.invoice_id, "normalised", detail)


async def _build_evidence(
    session: AsyncSession, invoice: Invoice, policy: Policy
) -> tuple[CanonicalInvoice, Any, Evidence]:
    if invoice.current_extraction_id is None:
        raise StageError("evidence_gathered", "no current extraction")
    record = await ExtractionRepository(session).get(invoice.current_extraction_id)
    if record is None:
        raise StageError("evidence_gathered", "current extraction is missing")
    canonical = CanonicalInvoice.model_validate(record.canonical_json)

    vendor_ev = await gather_vendor_evidence(session, canonical)
    # po candidates
    po_ev = await gather_po_candidates(
        session,
        canonical,
        vendor_ev.matched_vendor_id,
        policy,
        invoice_id=invoice.invoice_id,
        extraction_id=record.extraction_id,
    )
    # vendor/po mismatch
    if vendor_ev.matched_vendor_id and po_ev.selected_po:
        # fetch po vendor
        from app.db.models import PurchaseOrder

        po = await session.get(PurchaseOrder, po_ev.selected_po)
        if po is not None and po.vendor_id != vendor_ev.matched_vendor_id:
            po_ev.vendor_mismatch = True
            vendor_ev.vendor_po_mismatch = True
    dup_ev = await gather_duplicates(
        session,
        canonical,
        invoice_id=invoice.invoice_id,
        file_sha256=invoice.file_sha256,
    )
    # remaining balance
    if po_ev.selected_po:
        amt, qty = await compute_remaining(session, po_ev.selected_po)
        po_ev.remaining_amount = amt
        po_ev.remaining_qty = qty

    evidence = Evidence(vendor=vendor_ev, po=po_ev, duplicates=dup_ev)
    evidence.file_sha256 = invoice.file_sha256
    evidence.invoice_date = canonical.invoice_date
    return canonical, record, evidence


async def run_evidence_gathered(
    session: AsyncSession, invoice: Invoice, policy: Policy, *, ocr_engine: OcrEngine | None = None
) -> StageResult:
    canonical, record, evidence = await _build_evidence(session, invoice, policy)
    await _set_status(session, invoice, "evidence_gathered")
    detail = {
        "extraction_id": record.extraction_id,
        "vendor_status": evidence.vendor.status,
        "po_selected": evidence.po.selected_po,
        "duplicate_hits": len(evidence.duplicates.hits),
    }
    await _audit(session, invoice, stage="evidence_gathered", result="ok", detail=detail)
    return StageResult("evidence_gathered", invoice.invoice_id, "evidence_gathered", detail)


async def run_decided(
    session: AsyncSession, invoice: Invoice, policy: Policy, *, ocr_engine: OcrEngine | None = None
) -> StageResult:
    canonical, record, evidence = await _build_evidence(session, invoice, policy)
    result = decide(canonical, evidence, policy)
    attach_explanation(result, canonical, evidence)

    # create reservation if needed
    if evidence.po.selected_po and canonical.grand_total is not None:
        state = (
            "active"
            if result.decision == "APPROVED"
            else "provisional"
            if result.decision == "NEEDS_REVIEW"
            else None
        )
        if state and policy.reservations.provisional_for_review or state == "active":
            if state == "provisional" and not policy.reservations.provisional_for_review:
                state = None
        if state in ("active", "provisional"):
            await reserve(
                session,
                po_number=evidence.po.selected_po,
                invoice_id=invoice.invoice_id,
                amount=canonical.grand_total,
                qty=Decimal("0"),
                state=state,
                policy=policy,
                reason=result.decision,
            )

    # persist decision run
    run = DecisionRun(
        invoice_id=invoice.invoice_id,
        extraction_id=record.extraction_id,
        policy_version=policy.policy_version,
        decision=result.decision,
        explanation_text=result.explanation,
    )
    session.add(run)
    await session.flush()
    for f in result.findings:
        vr = ValidationResult(
            invoice_id=invoice.invoice_id,
            decision_run_id=run.decision_run_id,
            rule_id=f.rule_id,
            status=f.status,
            severity=f.severity,
            reason_code=f.reason_code,
            inputs_json=f.inputs,
            message=f.message,
        )
        session.add(vr)
    await session.flush()

    await _set_status(session, invoice, "decided")
    detail = {
        "extraction_id": record.extraction_id,
        "decision_run_id": run.decision_run_id,
        "decision": result.decision,
        "findings": len(result.findings),
    }
    await _audit(session, invoice, stage="decided", result=result.decision, detail=detail)
    return StageResult("decided", invoice.invoice_id, "decided", detail)


STAGE_HANDLERS = {
    "typed": run_typed,
    "text_extracted": run_text_extracted,
    "fields_extracted": run_fields_extracted,
    "normalised": run_normalised,
    "evidence_gathered": run_evidence_gathered,
    "decided": run_decided,
}


async def run_stage(
    session: AsyncSession,
    invoice: Invoice,
    stage: str,
    policy: Policy,
    *,
    ocr_engine: OcrEngine | None = None,
) -> StageResult:
    """Run one stage by name."""
    handler = STAGE_HANDLERS.get(stage)
    if handler is None:
        raise StageError(stage, f"unknown stage {stage!r}")
    return await handler(session, invoice, policy, ocr_engine=ocr_engine)


__all__ = [
    "STAGES",
    "STAGE_HANDLERS",
    "StageError",
    "StageResult",
    "default_ocr_engine",
    "next_stage",
    "pages_from_rows",
    "run_fields_extracted",
    "run_normalised",
    "run_evidence_gathered",
    "run_decided",
    "run_stage",
    "run_text_extracted",
    "run_typed",
]
