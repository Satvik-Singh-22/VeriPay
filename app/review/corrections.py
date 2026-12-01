"""Human field corrections (T3.2).

A correction never edits an extraction in place. It writes a new
``human_correction`` extraction version, re-normalises the values, re-gathers
evidence and re-runs the decision engine (hard rule 8).
"""

from __future__ import annotations

import copy
import re
from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.invoice import CanonicalInvoice
from app.db.models import FieldEvidence, Invoice, ReviewAction
from app.db.repositories import (
    AuditRepository,
    EvidenceRepository,
    ExtractionRepository,
    InvoiceLineRepository,
    InvoiceRepository,
)
from app.normalisation import (
    normalise_currency,
    parse_date,
    parse_decimal,
)
from app.policy.schema import Policy
from app.review.decision_service import DecisionRecord, rerun_decision
from app.review.errors import ConflictError, ReviewValidationError

_TERMINAL_STATUSES = {"approved", "rejected"}

_TOP_LEVEL_PATHS = {
    "vendor.name",
    "vendor.tax_id",
    "vendor.address",
    "vendor.bank_account",
    "invoice_number",
    "invoice_date",
    "due_date",
    "po_number",
    "currency",
    "payment_terms",
    "prices_tax_inclusive",
    "subtotal",
    "discount",
    "shipping",
    "grand_total",
    "tax.total",
}

_DECIMAL_PATHS = {"subtotal", "discount", "shipping", "grand_total", "tax.total"}
_DATE_PATHS = {"invoice_date", "due_date"}

_LINE_FIELDS = {
    "description",
    "sku",
    "quantity",
    "unit",
    "unit_price",
    "discount",
    "tax_rate",
    "tax_amount",
    "line_total",
}
_LINE_DECIMAL_FIELDS = {
    "quantity",
    "unit_price",
    "discount",
    "tax_rate",
    "tax_amount",
    "line_total",
}

_LINE_PATH_RE = re.compile(r"^line_items\[(\d+)\]\.([a-z_]+)$")
_CHUNK_LINE_RE = re.compile(r"^line_items\[(\d+)\]$")


def _parts(path: str) -> list[str | int]:
    parts: list[str | int] = []
    for chunk in path.split("."):
        match = _CHUNK_LINE_RE.match(chunk)
        if match:
            parts.append("line_items")
            parts.append(int(match.group(1)))
        else:
            parts.append(chunk)
    return parts


def _get(data: Any, path: str) -> Any:
    current = data
    for part in _parts(path):
        if current is None:
            return None
        if isinstance(part, int):
            if not isinstance(current, list) or part >= len(current):
                return None
            current = current[part]
        else:
            if not isinstance(current, dict):
                return None
            current = current.get(part)
    return current


def _set(data: dict[str, Any], path: str, value: Any) -> None:
    parts = _parts(path)
    current: Any = data
    for index, part in enumerate(parts[:-1]):
        following = parts[index + 1]
        if isinstance(part, int):
            if not isinstance(current, list) or part >= len(current):
                raise ReviewValidationError(f"line item {part} does not exist")
            if current[part] is None:
                current[part] = {} if isinstance(following, str) else []
            current = current[part]
            continue
        if part not in current or current[part] is None:
            if path == "tax.total":
                current[part] = {"total": None, "breakdown": []}
            else:
                current[part] = {} if isinstance(following, str) else []
        current = current[part]
    final = parts[-1]
    if isinstance(final, int):
        raise ReviewValidationError("a line index cannot be assigned a value")
    if not isinstance(current, dict):
        raise ReviewValidationError(f"cannot set {path}")
    current[final] = value


def _check_path(path: str) -> None:
    if path in _TOP_LEVEL_PATHS:
        return
    match = _LINE_PATH_RE.match(path)
    if match and match.group(2) in _LINE_FIELDS:
        return
    raise ReviewValidationError(f"field {path!r} cannot be corrected")


def _convert(path: str, value: Any) -> Any:
    """Normalise a human-entered value; ``None`` clears the field."""
    if value is None:
        return None
    text = str(value).strip()
    if text == "":
        return None
    if path in _DATE_PATHS:
        parsed_date = parse_date(text)
        if parsed_date is None:
            raise ReviewValidationError(f"could not parse a date for {path}")
        return parsed_date.isoformat()
    if path == "currency":
        currency = normalise_currency(text)
        if currency is None:
            raise ReviewValidationError("currency must be a three-letter code")
        return currency
    if path == "prices_tax_inclusive":
        lowered = text.lower()
        if lowered in {"true", "yes", "1"}:
            return True
        if lowered in {"false", "no", "0"}:
            return False
        raise ReviewValidationError("prices_tax_inclusive must be true or false")
    if path in _DECIMAL_PATHS:
        parsed_number = parse_decimal(text)
        if parsed_number is None:
            raise ReviewValidationError(f"could not parse a number for {path}")
        return str(parsed_number)
    match = _LINE_PATH_RE.match(path)
    if match and match.group(2) in _LINE_DECIMAL_FIELDS:
        line_number = parse_decimal(text)
        if line_number is None:
            raise ReviewValidationError(f"could not parse a number for {path}")
        return str(line_number)
    if path in {"invoice_number", "po_number", "vendor.tax_id"}:
        return text.upper()
    return text


def _json_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    return value


async def apply_correction(
    session: AsyncSession,
    invoice: Invoice,
    policy: Policy,
    *,
    changes: dict[str, Any],
    reason: str,
    actor: str,
) -> DecisionRecord:
    """Create a new extraction version from *changes* and re-run the decision."""
    if invoice.status in _TERMINAL_STATUSES:
        raise ConflictError("a resolved invoice can no longer be corrected")
    if not reason or not reason.strip():
        raise ReviewValidationError("a reason is required for a correction")
    if not changes:
        raise ReviewValidationError("at least one field must be corrected")

    extractions = ExtractionRepository(session)
    previous = await extractions.latest_for_invoice(invoice.invoice_id)
    if previous is None:
        raise ConflictError("invoice has no extraction to correct")

    original: dict[str, Any] = copy.deepcopy(previous.canonical_json)
    updated: dict[str, Any] = copy.deepcopy(original)
    field_evidence: dict[str, Any] = updated.setdefault("field_evidence", {})

    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    changed_paths: list[str] = []
    for path, value in changes.items():
        _check_path(path)
        before[path] = _json_value(_get(updated, path))
        converted = _convert(path, value)
        _set(updated, path, converted)
        after[path] = _json_value(converted)
        changed_paths.append(path)
        field_evidence[path] = {
            "confidence": 1.0,
            "page": 1,
            "bbox": [],
            "method": "human_correction",
            "source_verified": True,
        }

    try:
        canonical = CanonicalInvoice.model_validate(updated)
    except ValidationError as exc:
        # Report the failing field path only, never the submitted contents.
        locations = sorted(
            {".".join(str(part) for part in error["loc"]) for error in exc.errors()}
        )
        raise ReviewValidationError(
            "corrected values are not a valid invoice: " + ", ".join(locations)
        ) from exc

    version = previous.version + 1
    extraction = await extractions.create(
        invoice_id=invoice.invoice_id,
        version=version,
        source="human_correction",
        canonical_json=canonical.model_dump(mode="json"),
        created_by=actor,
    )

    evidence_rows = await _evidence_rows(session, previous.extraction_id, updated, changed_paths)
    await EvidenceRepository(session).create_many(extraction.extraction_id, evidence_rows)
    await InvoiceLineRepository(session).create_many(
        extraction.extraction_id,
        [line.model_dump() for line in canonical.line_items],
    )
    await InvoiceRepository(session).set_current_extraction(invoice, extraction.extraction_id)

    session.add(
        ReviewAction(
            invoice_id=invoice.invoice_id,
            reviewer_id=actor,
            action="correct_field",
            before_json=before,
            after_json=after,
            reason=reason.strip(),
        )
    )
    await session.flush()
    await AuditRepository(session).append(
        invoice_id=invoice.invoice_id,
        stage="correction",
        actor=actor,
        input_ref=extraction.extraction_id,
        result="ok",
        detail={
            "extraction_id": extraction.extraction_id,
            "extraction_version": version,
            "fields": sorted(changed_paths),
        },
    )

    return await rerun_decision(
        session,
        invoice,
        policy,
        actor=actor,
        audit_stage="decided",
        audit_detail={"trigger": "correction"},
    )


async def _evidence_rows(
    session: AsyncSession,
    previous_extraction_id: str,
    updated: dict[str, Any],
    changed_paths: list[str],
) -> list[dict[str, Any]]:
    """Carry provenance forward, replacing the corrected fields with human evidence."""
    changed = set(changed_paths)
    stmt = select(FieldEvidence).where(FieldEvidence.extraction_id == previous_extraction_id)
    previous_rows = list((await session.execute(stmt)).scalars().all())

    rows: list[dict[str, Any]] = []
    for row in previous_rows:
        if row.field_path in changed:
            continue
        rows.append(
            {
                "field_path": row.field_path,
                "raw_value": row.raw_value,
                "normalised_value": _string_value(_get(updated, row.field_path)),
                "confidence": float(row.confidence),
                "page": row.page,
                "bbox": list(row.bbox),
                "method": row.method,
                "source_verified": bool(row.source_verified),
            }
        )
    for path in changed_paths:
        rows.append(
            {
                "field_path": path,
                "raw_value": None,
                "normalised_value": _string_value(_get(updated, path)),
                "confidence": 1.0,
                "page": 1,
                "bbox": [],
                "method": "human_correction",
                "source_verified": True,
            }
        )
    return rows


def _string_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return None
    return str(value)


__all__ = ["apply_correction"]
