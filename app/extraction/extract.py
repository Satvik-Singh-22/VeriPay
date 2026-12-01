"""Assemble a canonical invoice from page text with per-field evidence."""

from __future__ import annotations

import hashlib
import re
from decimal import Decimal
from typing import Any

from app.contracts.document import DocumentPage
from app.contracts.invoice import (
    CanonicalInvoice,
    FieldEvidence,
    LineItem,
    Tax,
    TaxBreakdown,
    Vendor,
)
from app.extraction.llm import LLMExtractor
from app.extraction.result import ExtractionDraft, FieldMatch
from app.extraction.rules import (
    detect_document_type,
    extract_financials,
    extract_header,
    extract_line_items,
)
from app.extraction.verify import verify_value
from app.normalisation.currency import normalise_currency
from app.normalisation.dates import parse_date
from app.normalisation.names import normalise_vendor_name
from app.normalisation.numbers import parse_decimal
from app.policy.schema import Policy

_AMOUNT_PATHS = {"subtotal", "discount", "shipping", "tax.total", "grand_total"}
_DATE_PATHS = {"invoice_date", "due_date"}
_TEXT_PATHS = {
    "invoice_number",
    "po_number",
    "payment_terms",
    "vendor.tax_id",
    "vendor.address",
    "vendor.bank_account",
}


def _parse_value(path: str, raw: str) -> Any:
    if path in _DATE_PATHS:
        return parse_date(raw)
    if path in _AMOUNT_PATHS:
        return parse_decimal(raw)
    if path == "currency":
        return normalise_currency(raw)
    if path == "vendor.name":
        return normalise_vendor_name(raw)
    if path == "vendor.bank_account":
        digits = re.sub(r"[^0-9A-Za-z]", "", raw).upper()
        if not digits:
            return None
        # Only a fingerprint is kept; raw account numbers never enter the DB.
        return hashlib.sha256(digits.encode("utf-8")).hexdigest()
    if path in _TEXT_PATHS:
        return raw.strip() or None
    return raw.strip() or None


def _verify_field(match: FieldMatch, pages: list[DocumentPage]) -> FieldMatch:
    if match.value is None:
        return match
    result = verify_value(match.raw, pages)
    if result.verified:
        return FieldMatch(
            raw=match.raw,
            value=match.value,
            page=result.page or match.page,
            bbox=result.bbox or match.bbox,
            confidence=match.confidence,
            method=match.method,
            source_verified=True,
        )
    return FieldMatch(
        raw=match.raw,
        value=None,
        page=match.page,
        bbox=match.bbox,
        confidence=0.0,
        method=match.method,
        source_verified=False,
    )


def _llm_gap_fill(
    pages: list[DocumentPage],
    fields: dict[str, FieldMatch],
    llm: LLMExtractor,
) -> None:
    joined = "\n".join(page.text for page in pages)
    requested = [
        "invoice_number",
        "invoice_date",
        "due_date",
        "po_number",
        "currency",
        "subtotal",
        "discount",
        "shipping",
        "tax.total",
        "grand_total",
        "vendor.name",
        "vendor.tax_id",
        "payment_terms",
    ]
    proposals = llm.extract(joined, requested)
    for path in requested:
        current = fields.get(path)
        if current is not None and current.value is not None:
            continue
        raw = proposals.get(path)
        if raw is None or not str(raw).strip():
            continue
        text = str(raw).strip()
        fields[path] = FieldMatch(
            raw=text,
            value=_parse_value(path, text),
            page=1,
            bbox=(0.0, 0.0, 0.0, 0.0),
            confidence=0.80,
            method=f"llm:{llm.name}",
            source_verified=False,
        )


def _concrete_paths(path: str, line_count: int) -> list[str]:
    if "[]" not in path:
        return [path]
    prefix, suffix = path.split("[]", 1)
    if prefix != "line_items.":
        return []
    return [f"line_items[{index}]{suffix}" for index in range(line_count)]


def _set_path(invoice: CanonicalInvoice, path: str, value: None) -> None:
    if path.startswith("vendor."):
        setattr(invoice.vendor, path.split(".", 1)[1], value)
        return
    if path.startswith("line_items[") and "]." in path:
        index_text, field = path[len("line_items[") :].split("].", 1)
        setattr(invoice.line_items[int(index_text)], field, value)
        return
    setattr(invoice, path, value)


def _field_value(fields: dict[str, FieldMatch], path: str) -> Any:
    match = fields.get(path)
    return None if match is None else match.value


def _build_invoice(
    fields: dict[str, FieldMatch],
    breakdown: list[TaxBreakdown],
    document_type: str,
    line_items: list[LineItem],
) -> CanonicalInvoice:
    tax_total = _field_value(fields, "tax.total")
    tax = None
    if tax_total is not None:
        tax = Tax(total=tax_total, breakdown=breakdown)
    elif breakdown:
        # A stated breakdown lets the total be derived exactly; this is not an
        # invented value, but it is not treated as a separately stated total.
        tax = Tax(total=sum((row.amount for row in breakdown), Decimal("0")), breakdown=breakdown)

    invoice = CanonicalInvoice(
        document_type=document_type,  # type: ignore[arg-type]
        vendor=Vendor(
            name=_field_value(fields, "vendor.name"),
            address=_field_value(fields, "vendor.address"),
            tax_id=_field_value(fields, "vendor.tax_id"),
            bank_account=_field_value(fields, "vendor.bank_account"),
        ),
        invoice_number=_field_value(fields, "invoice_number"),
        invoice_date=_field_value(fields, "invoice_date"),
        due_date=_field_value(fields, "due_date"),
        po_number=_field_value(fields, "po_number"),
        po_number_inferred=False,
        currency=_field_value(fields, "currency"),
        payment_terms=_field_value(fields, "payment_terms"),
        prices_tax_inclusive=_field_value(fields, "prices_tax_inclusive"),
        subtotal=_field_value(fields, "subtotal"),
        discount=_field_value(fields, "discount"),
        shipping=_field_value(fields, "shipping"),
        tax=tax,
        grand_total=_field_value(fields, "grand_total"),
        line_items=line_items,
        extraction_source="machine",
    )
    return invoice


def _add_missing_evidence(
    invoice: CanonicalInvoice,
    fields: dict[str, FieldMatch],
    policy: Policy,
) -> None:
    paths = list(dict.fromkeys([*policy.confidence.critical_fields, *policy.required_fields]))
    for path in paths:
        for concrete in _concrete_paths(path, len(invoice.line_items)):
            if concrete in fields:
                continue
            # Spec s4: po_number is critical only when it is present on the invoice.
            if concrete == "po_number":
                continue
            fields[concrete] = FieldMatch(
                raw="",
                value=None,
                page=1,
                bbox=(0.0, 0.0, 0.0, 0.0),
                confidence=0.0,
                method="missing",
                source_verified=False,
            )


def _apply_confidence_policy(
    invoice: CanonicalInvoice,
    fields: dict[str, FieldMatch],
    policy: Policy,
) -> None:
    paths = list(dict.fromkeys([*policy.confidence.critical_fields, *policy.required_fields]))
    low = policy.confidence.review_band_low
    for path in paths:
        for concrete in _concrete_paths(path, len(invoice.line_items)):
            match = fields.get(concrete)
            if match is None or match.value is None:
                continue
            if match.confidence >= low:
                continue
            _set_path(invoice, concrete, None)
            fields[concrete] = FieldMatch(
                raw=match.raw,
                value=None,
                page=match.page,
                bbox=match.bbox,
                confidence=match.confidence,
                method=match.method,
                source_verified=match.source_verified,
            )


def extract_invoice(
    pages: list[DocumentPage],
    policy: Policy,
    *,
    llm: LLMExtractor | None = None,
) -> ExtractionDraft:
    """Extract a canonical invoice and per-field evidence from parsed pages."""
    header_fields, header_text = extract_header(pages)
    financial_fields, breakdown = extract_financials(pages)
    line_items, line_evidence = extract_line_items(pages)

    fields: dict[str, FieldMatch] = {}
    fields.update(header_fields)
    fields.update(financial_fields)
    fields.update(line_evidence)

    if llm is not None:
        _llm_gap_fill(pages, fields, llm)

    verified = {path: _verify_field(match, pages) for path, match in fields.items()}
    invoice = _build_invoice(
        verified,
        breakdown,
        detect_document_type(header_text),
        line_items,
    )
    _add_missing_evidence(invoice, verified, policy)
    _apply_confidence_policy(invoice, verified, policy)

    invoice.field_evidence = {
        path: FieldEvidence(
            confidence=match.confidence,
            page=match.page,
            bbox=list(match.bbox),
            method=match.method,
            source_verified=match.source_verified,
        )
        for path, match in verified.items()
    }
    return ExtractionDraft(invoice=invoice, fields=verified)


__all__ = ["extract_invoice"]
