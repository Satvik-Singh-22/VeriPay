"""Assemble the full review payload from persisted rows (T3.1)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.invoice import CanonicalInvoice
from app.db.models import (
    DecisionRun,
    FieldEvidence,
    Invoice,
    PipelineJob,
    PurchaseOrder,
    ReviewAction,
    ValidationResult,
)
from app.db.models import (
    POCandidate as POCandidateRow,
)
from app.db.repositories import AuditRepository, ExtractionRepository
from app.policy.schema import Policy

_CORE_FIELDS: tuple[str, ...] = (
    "vendor.name",
    "vendor.tax_id",
    "invoice_number",
    "invoice_date",
    "due_date",
    "po_number",
    "currency",
    "subtotal",
    "tax.total",
    "grand_total",
)


def _value_at(data: Any, path: str) -> Any:
    current = data
    for part in path.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _stringify(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return None
    if isinstance(value, Decimal):
        return str(value)
    return str(value)


async def build_review_payload(
    session: AsyncSession, invoice: Invoice, policy: Policy
) -> dict[str, Any]:
    """Return every section the review API and screen need."""
    extraction = await ExtractionRepository(session).latest_for_invoice(invoice.invoice_id)
    canonical = (
        CanonicalInvoice.model_validate(extraction.canonical_json)
        if extraction is not None
        else None
    )

    run = await _latest_run(session, invoice.invoice_id)
    results = await _results(session, run)
    evidence = (run.evidence_json if run is not None else None) or {}

    field_rows = await _field_rows(session, extraction.extraction_id if extraction else None)
    field_map = {row.field_path: row for row in field_rows}

    fields = [
        _field_entry(path, canonical, field_map, policy) for path in _CORE_FIELDS
    ]
    lines = _line_entries(canonical, field_map, policy)

    candidates = await _candidates(session, invoice.invoice_id, extraction, policy)

    financial: dict[str, Any] = {}
    for result in results:
        if result.rule_id == "AMOUNT_VARIANCE" and result.inputs_json:
            financial = dict(result.inputs_json)
            break
    po_evidence = evidence.get("po", {}) if isinstance(evidence, dict) else {}
    financial.update(
        {
            "po_total_value": po_evidence.get("po_total_value"),
            "remaining_amount": po_evidence.get("remaining_amount"),
            "remaining_qty": po_evidence.get("remaining_qty"),
            "po_tax_basis": po_evidence.get("po_tax_basis"),
            "selected_po": po_evidence.get("selected_po"),
            "selection_basis": po_evidence.get("selection_basis"),
        }
    )

    actions = await _review_actions(session, invoice.invoice_id)
    audit_events = await AuditRepository(session).list_for_invoice(invoice.invoice_id)
    failed_job = await _latest_failed_job(session, invoice.invoice_id)
    failed = [result for result in results if result.status == "failed"]

    return {
        "file_url": f"/invoices/{invoice.invoice_id}/file",
        "invoice": {
            "invoice_id": invoice.invoice_id,
            "status": invoice.status,
            "pdf_type": invoice.pdf_type,
            "received_at": invoice.received_at.isoformat() if invoice.received_at else None,
            "file_sha256": invoice.file_sha256,
        },
        "processing_error": (
            {
                "stage": failed_job.stage,
                "error": failed_job.last_error,
                "attempts": failed_job.attempts,
            }
            if failed_job is not None
            else None
        ),
        "three_way_matching": {
            "status": "not_implemented",
            "note": "Three-way matching (GRN) is not implemented — requires goods-receipt data.",
        },
        "extraction": {
            "extraction_id": extraction.extraction_id if extraction else None,
            "version": extraction.version if extraction else None,
            "source": extraction.source if extraction else None,
            "created_at": (
                extraction.created_at.isoformat()
                if extraction is not None and extraction.created_at
                else None
            ),
            "canonical": extraction.canonical_json if extraction else None,
        },
        "fields": fields,
        "lines": lines,
        "vendor": evidence.get("vendor", {}),
        "po_candidates": candidates,
        "financial": financial,
        "duplicates": evidence.get("duplicates", {"hits": []}),
        "validation": {
            "passed": [ _result_dict(row) for row in results if row.status == "passed"],
            "failed": [_result_dict(row) for row in failed],
            "skipped": [ _result_dict(row) for row in results if row.status == "skipped"],
            "counts": {
                "passed": sum(1 for row in results if row.status == "passed"),
                "failed": len(failed),
                "skipped": sum(1 for row in results if row.status == "skipped"),
            },
        },
        "decision": {
            "decision_run_id": run.decision_run_id if run else None,
            "decision": run.decision if run else None,
            "explanation": run.explanation_text if run else None,
            "policy_version": run.policy_version if run else None,
            "created_at": run.created_at.isoformat() if run is not None else None,
        },
        "review_actions": [
            {
                "action_id": row.action_id,
                "reviewer_id": row.reviewer_id,
                "action": row.action,
                "before": row.before_json,
                "after": row.after_json,
                "reason": row.reason,
                "created_at": row.created_at.isoformat(),
            }
            for row in actions
        ],
        "audit_events": [
            {
                "event_id": event.event_id,
                "sequence": event.sequence,
                "timestamp": event.ts.isoformat(),
                "stage": event.stage,
                "actor": event.actor,
                "result": event.result,
                "detail": event.detail_json,
            }
            for event in audit_events
        ],
    }


def _field_entry(
    path: str,
    canonical: CanonicalInvoice | None,
    field_map: dict[str, FieldEvidence],
    policy: Policy,
) -> dict[str, Any]:
    value = _stringify(_value_at(canonical.model_dump(mode="json"), path)) if canonical else None
    row = field_map.get(path)
    confidence = float(row.confidence) if row is not None else None
    return {
        "path": path,
        "value": value,
        "confidence": confidence,
        "flag": _flag(confidence, policy),
        "source_verified": bool(row.source_verified) if row is not None else None,
        "method": row.method if row is not None else None,
        "page": row.page if row is not None else None,
    }


def _line_entries(
    canonical: CanonicalInvoice | None,
    field_map: dict[str, FieldEvidence],
    policy: Policy,
) -> list[dict[str, Any]]:
    if canonical is None:
        return []
    entries: list[dict[str, Any]] = []
    for index, line in enumerate(canonical.line_items):
        confidence_path = f"line_items[{index}].line_total"
        row = field_map.get(confidence_path)
        confidence = float(row.confidence) if row is not None else None
        entries.append(
            {
                "index": index,
                "description": line.description,
                "sku": line.sku,
                "quantity": _stringify(line.quantity),
                "unit": line.unit,
                "unit_price": _stringify(line.unit_price),
                "tax_rate": _stringify(line.tax_rate),
                "tax_amount": _stringify(line.tax_amount),
                "line_total": _stringify(line.line_total),
                "confidence": confidence,
                "flag": _flag(confidence, policy),
            }
        )
    return entries


def _flag(confidence: float | None, policy: Policy) -> str:
    if confidence is None:
        return "missing"
    if confidence < policy.confidence.review_band_low:
        return "low"
    if confidence < policy.confidence.accept_at_or_above:
        return "review"
    return "accepted"


async def _latest_run(session: AsyncSession, invoice_id: str) -> DecisionRun | None:
    stmt = (
        select(DecisionRun)
        .where(DecisionRun.invoice_id == invoice_id)
        .order_by(DecisionRun.created_at.desc(), DecisionRun.decision_run_id.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def _results(
    session: AsyncSession, run: DecisionRun | None
) -> list[ValidationResult]:
    if run is None:
        return []
    stmt = select(ValidationResult).where(
        ValidationResult.decision_run_id == run.decision_run_id
    )
    return list((await session.execute(stmt)).scalars().all())


async def _field_rows(
    session: AsyncSession, extraction_id: str | None
) -> list[FieldEvidence]:
    if extraction_id is None:
        return []
    stmt = select(FieldEvidence).where(FieldEvidence.extraction_id == extraction_id)
    return list((await session.execute(stmt)).scalars().all())


async def _candidates(
    session: AsyncSession,
    invoice_id: str,
    extraction: Any,
    policy: Policy,
) -> list[dict[str, Any]]:
    if extraction is None:
        return []
    stmt = (
        select(POCandidateRow)
        .where(
            POCandidateRow.invoice_id == invoice_id,
            POCandidateRow.extraction_id == extraction.extraction_id,
        )
        .order_by(POCandidateRow.rank.asc())
    )
    rows = list((await session.execute(stmt)).scalars().all())
    entries: list[dict[str, Any]] = []
    for row in rows:
        po = await session.get(PurchaseOrder, row.po_number)
        entries.append(
            {
                "po_number": row.po_number,
                "score": float(row.score),
                "breakdown": row.score_breakdown_json,
                "rank": row.rank,
                "selected": row.selected,
                "selection_basis": row.selection_basis,
                "meets_min_score": float(row.score) >= policy.po_matching.min_score,
                "po_status": po.status if po is not None else None,
                "po_currency": po.currency if po is not None else None,
                "po_total_value": str(po.total_value) if po is not None else None,
                "vendor_id": po.vendor_id if po is not None else None,
            }
        )
    return entries


async def _review_actions(session: AsyncSession, invoice_id: str) -> list[ReviewAction]:
    stmt = (
        select(ReviewAction)
        .where(ReviewAction.invoice_id == invoice_id)
        .order_by(ReviewAction.created_at.asc())
    )
    return list((await session.execute(stmt)).scalars().all())


async def _latest_failed_job(session: AsyncSession, invoice_id: str) -> PipelineJob | None:
    stmt = (
        select(PipelineJob)
        .where(PipelineJob.invoice_id == invoice_id, PipelineJob.status == "failed")
        .order_by(PipelineJob.job_id.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


def _result_dict(row: ValidationResult) -> dict[str, Any]:
    return {
        "rule_id": row.rule_id,
        "status": row.status,
        "severity": row.severity,
        "reason_code": row.reason_code,
        "inputs": row.inputs_json,
        "message": row.message,
    }


__all__ = ["build_review_payload"]
