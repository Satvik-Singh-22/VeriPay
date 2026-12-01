"""Rule-based extraction of header, financial and line-item fields."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from app.contracts.document import BBox, DocumentPage, PageLine, PageWord
from app.contracts.invoice import LineItem, TaxBreakdown
from app.extraction.result import FieldMatch
from app.normalisation.currency import normalise_currency
from app.normalisation.dates import parse_date
from app.normalisation.names import normalise_vendor_name
from app.normalisation.numbers import parse_decimal, parse_percentage
from app.normalisation.tax import detect_tax_inclusive
from app.normalisation.units import normalise_unit

_AMOUNT = r"[\(\-]?\s*(?:₹|Rs\.?|INR|\$|USD|€|EUR|£|GBP)?\s*\d[\d,]*(?:\.\d{1,2})?\s*\)?"
_DATE_TOKEN = (
    r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}"
    r"|\d{4}-\d{2}-\d{2}"
    r"|\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4}"
    r"|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}"
)

# An optional alphabetic prefix may be separated from the numeric part by a
# single space, so ``INV 1042`` and ``INV-1042`` are both captured. The value
# must contain a digit and end with an alphanumeric character.
_DOC_NUMBER = r"(?:[A-Z]{2,}[ \-]?)?[A-Z0-9][A-Z0-9/\-]*\d[A-Z0-9/\-]*"
# POs are allowed to be entirely alphabetic (for example ``PO-CANCELLED``),
# unlike invoice numbers, so the PO pattern does not require a digit.
_PO_DOC_NUMBER = r"(?:[A-Z]{2,}[ \-]?)?[A-Z0-9][A-Z0-9/\-]*"

_INVOICE_NUMBER_RE = re.compile(
    r"(?i)\b(?:tax\s+)?(?:invoice|inv)\.?\s*(?:no|number|num|#)\.?\s*[:\-]?\s*"
    rf"(?P<value>{_DOC_NUMBER})"
)
_INVOICE_DATE_RE = re.compile(r"(?i)\binvoice\s+date\s*[:\-]?\s*(?P<value>" + _DATE_TOKEN + r")")
_DUE_DATE_RE = re.compile(r"(?i)\bdue\s+date\s*[:\-]?\s*(?P<value>" + _DATE_TOKEN + r")")
_PO_RE = re.compile(
    r"(?i)\b(?:p\.?\s*o\.?|purchase\s+order)\.?\s*(?:no|number|num|#)?\.?\s*[:\-]?\s*"
    rf"(?P<value>{_PO_DOC_NUMBER})"
)
_BANK_ACCOUNT_RE = re.compile(
    r"(?i)\b(?:bank\s+account|account\s+(?:no|number)|a/c\s*(?:no|number)?)"
    r"\s*[:\-]?\s*(?P<value>[A-Z0-9][A-Z0-9\- ]{5,33})"
)
_CURRENCY_RE = re.compile(
    r"(?i)\bcurrency\s*[:\-]?\s*(?P<value>[A-Z]{3}|₹|Rs\.?|\$|USD|INR|€|EUR|£|GBP)"
)
_GSTIN_RE = re.compile(
    r"(?i)\b(?:gstin|gst\s*in|gst\s*no|gst\s*number|tax\s*id)\s*[:\-]?\s*"
    r"(?P<value>[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z])"
)
_VENDOR_RE = re.compile(
    r"(?i)\b(?:vendor|supplier|seller|billed\s+by|from)\s*[:\-]\s*(?P<value>[^\n]{2,})"
)
_PAYMENT_TERMS_RE = re.compile(r"(?i)\bpayment\s+terms?\s*[:\-]\s*(?P<value>[^\n]+)")

_SKIP_VENDOR_LINE = re.compile(
    r"(?i)^(?:tax\s+)?invoice$|^credit\s+note$|^debit\s+note$|^advance$|"
    r"^original|^duplicate|^bill\s+of|^invoice\s+no|^invoice\s+date|"
    r"^gstin|^po\s*(?:no|number)|^currency|^purchase\s+order"
)

_SUBTOTAL_LABEL = r"\b(?:sub\s*total|subtotal|taxable\s+value|net\s+amount|amount\s+before\s+tax)"
_DISCOUNT_LABEL = r"\b(?:discount|less)\s*[:\-]?"
_SHIPPING_LABEL = r"\b(?:shipping|freight|delivery|packing)"
_TAX_TOTAL_LABEL = r"\b(?:total\s+tax|tax\s+total|gst\s+total|total\s+gst)"
_GRAND_TOTAL_LABEL = (
    r"\b(?:grand\s+total|invoice\s+total|total\s+amount|amount\s+due|"
    r"net\s+payable|total\s+payable|amount\s+payable)"
)

_TAX_LINE_RE = re.compile(
    r"(?i)\b(?P<type>CGST|SGST|IGST|CESS)\b\s*(?:@|at)?\s*"
    r"(?P<rate>\d+(?:\.\d+)?)\s*%?\s*[:\-]?\s*"
    r"(?P<amount>" + _AMOUNT + r")"
)

_COLUMN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "description": ("description", "item", "particulars", "product", "goods"),
    "sku": ("sku", "item code", "code", "hsn", "hsn/sac"),
    "quantity": ("qty", "quantity", "qnty"),
    "unit": ("unit", "uom"),
    "unit_price": ("unit price", "unit rate", "rate", "price"),
    "tax_rate": ("tax rate", "gst rate", "tax %", "gst %"),
    "tax_amount": ("tax amount", "gst amount", "tax amt", "tax"),
    "line_total": ("line total", "amount", "total", "value"),
}

_ROW_STOP = re.compile(
    r"(?i)^(?:sub\s*total|subtotal|grand\s+total|total\s+tax|tax\s+total|"
    r"igst|cgst|sgst|cess|amount\s+in\s+words|terms|bank|payment)"
)

_FALLBACK_LINE_RE = re.compile(
    r"^(?P<description>.+?)\s{2,}(?P<quantity>\d[\d,.]*)\s+"
    r"(?P<unit>[A-Za-z]{2,5})\s+(?P<unit_price>\d[\d,.]*)\s+"
    r"(?P<tax_rate>\d+(?:\.\d+)?)\s*%?\s+(?P<tax_amount>\d[\d,.]*)\s+"
    r"(?P<line_total>\d[\d,.]*)\s*$"
)


@dataclass(frozen=True)
class _Match:
    match: re.Match[str]
    line: PageLine
    page: DocumentPage


def _value_bbox(line: PageLine, raw: str) -> BBox:
    lowered = raw.strip().lower()
    if lowered:
        words = [word for word in line.words if word.text.strip().lower() in lowered]
        if words:
            return (
                min(word.bbox[0] for word in words),
                min(word.bbox[1] for word in words),
                max(word.bbox[2] for word in words),
                max(word.bbox[3] for word in words),
            )
    return line.bbox


def _cell_bbox(words: list[PageWord], fallback: BBox) -> BBox:
    if not words:
        return fallback
    return (
        min(word.bbox[0] for word in words),
        min(word.bbox[1] for word in words),
        max(word.bbox[2] for word in words),
        max(word.bbox[3] for word in words),
    )


def _field(page: DocumentPage, line: PageLine, raw: str, value: object) -> FieldMatch:
    return FieldMatch(
        raw=raw,
        value=value,
        page=page.page_number,
        bbox=_value_bbox(line, raw),
        confidence=line.confidence,
        method=page.method,
    )


def _find_first(pages: list[DocumentPage], pattern: re.Pattern[str]) -> _Match | None:
    for page in pages:
        for line in page.lines:
            match = pattern.search(line.text)
            if match is not None:
                return _Match(match=match, line=line, page=page)
    return None


def _find_amount(pages: list[DocumentPage], label_pattern: str) -> _Match | None:
    pattern = re.compile(rf"(?i)(?:{label_pattern})\s*[:\-]?\s*(?P<value>{_AMOUNT})")
    return _find_first(pages, pattern)


def _amount_match(match: _Match) -> FieldMatch | None:
    raw = match.match.group("value").strip()
    value = parse_decimal(raw)
    if value is None:
        return None
    return _field(match.page, match.line, raw, value)


def _header_text(pages: list[DocumentPage], limit: int = 8) -> str:
    lines: list[str] = []
    for page in pages:
        for line in page.lines:
            if line.text.strip():
                lines.append(line.text.strip())
                if len(lines) >= limit:
                    return "\n".join(lines)
    return "\n".join(lines)


def extract_header(
    pages: list[DocumentPage],
) -> tuple[dict[str, FieldMatch], str]:
    """Extract header fields and return them with the raw document type text."""
    fields: dict[str, FieldMatch] = {}

    match = _find_first(pages, _INVOICE_NUMBER_RE)
    if match is not None:
        raw = match.match.group("value").strip(" .,;:")
        fields["invoice_number"] = _field(match.page, match.line, raw, raw)

    match = _find_first(pages, _INVOICE_DATE_RE)
    if match is not None:
        raw = match.match.group("value").strip(" .,;:")
        parsed = parse_date(raw)
        if parsed is not None:
            fields["invoice_date"] = _field(match.page, match.line, raw, parsed)

    match = _find_first(pages, _DUE_DATE_RE)
    if match is not None:
        raw = match.match.group("value").strip(" .,;:")
        parsed = parse_date(raw)
        if parsed is not None:
            fields["due_date"] = _field(match.page, match.line, raw, parsed)

    match = _find_first(pages, _PO_RE)
    if match is not None:
        raw = match.match.group("value").strip(" .,;:")
        fields["po_number"] = _field(match.page, match.line, raw, raw)

    match = _find_first(pages, _CURRENCY_RE)
    if match is not None:
        raw = match.match.group("value").strip()
        code = normalise_currency(raw)
        if code is not None:
            fields["currency"] = _field(match.page, match.line, raw, code)

    match = _find_first(pages, _GSTIN_RE)
    if match is not None:
        raw = match.match.group("value").strip()
        fields["vendor.tax_id"] = _field(match.page, match.line, raw, raw)

    match = _find_first(pages, _BANK_ACCOUNT_RE)
    if match is not None:
        raw = match.match.group("value").strip(" .,;:-")
        fields["vendor.bank_account"] = _field(match.page, match.line, raw, raw)

    match = _find_first(pages, _VENDOR_RE)
    if match is not None:
        raw = match.match.group("value").strip(" .,;:")
        cleaned = normalise_vendor_name(raw)
        if cleaned:
            fields["vendor.name"] = _field(match.page, match.line, raw, cleaned)
    else:
        for page in pages:
            for line in page.lines[:6]:
                text = line.text.strip()
                if not text or _SKIP_VENDOR_LINE.search(text):
                    continue
                if sum(character.isalpha() for character in text) < 3:
                    continue
                if len(text.split()) < 2:
                    continue
                cleaned = normalise_vendor_name(text)
                if cleaned:
                    fields["vendor.name"] = _field(page, line, text, cleaned)
                    break
            if "vendor.name" in fields:
                break

    match = _find_first(pages, _PAYMENT_TERMS_RE)
    if match is not None:
        raw = match.match.group("value").strip()
        fields["payment_terms"] = _field(match.page, match.line, raw, raw)

    for page in pages:
        for line in page.lines:
            inclusive = detect_tax_inclusive(line.text)
            if inclusive is not None:
                fields["prices_tax_inclusive"] = _field(page, line, line.text.strip(), inclusive)
                break
        if "prices_tax_inclusive" in fields:
            break

    header_text = _header_text(pages)
    return fields, header_text


def detect_document_type(header_text: str) -> str:
    """Classify the document from its heading text."""
    lowered = header_text.lower()
    if "credit note" in lowered or "credit memo" in lowered:
        return "credit_note"
    if "debit note" in lowered or "debit memo" in lowered:
        return "debit_note"
    if re.search(r"(?i)\badvance\s+(?:receipt|payment|invoice)\b", header_text):
        return "advance"
    return "invoice"


def extract_financials(
    pages: list[DocumentPage],
) -> tuple[dict[str, FieldMatch], list[TaxBreakdown]]:
    """Extract subtotal, discount, shipping, tax and grand total."""
    fields: dict[str, FieldMatch] = {}

    for path, label in (
        ("subtotal", _SUBTOTAL_LABEL),
        ("discount", _DISCOUNT_LABEL),
        ("shipping", _SHIPPING_LABEL),
        ("tax.total", _TAX_TOTAL_LABEL),
        ("grand_total", _GRAND_TOTAL_LABEL),
    ):
        match = _find_amount(pages, label)
        if match is not None:
            amount = _amount_match(match)
            if amount is not None:
                fields[path] = amount

    if "grand_total" not in fields:
        # A plain "Total" is only used when no explicit grand-total label exists.
        pattern = re.compile(rf"(?i)(?<!sub)\btotal\b\s*[:\-]?\s*(?P<value>{_AMOUNT})")
        match = _find_first(pages, pattern)
        if match is not None:
            amount = _amount_match(match)
            if amount is not None:
                fields["grand_total"] = amount

    breakdown: list[TaxBreakdown] = []
    for page in pages:
        for line in page.lines:
            tax_match = _TAX_LINE_RE.search(line.text)
            if tax_match is None:
                continue
            rate = parse_percentage(tax_match.group("rate"))
            tax_amount = parse_decimal(tax_match.group("amount"))
            if rate is None or tax_amount is None:
                continue
            tax_type = tax_match.group("type").upper()
            breakdown.append(TaxBreakdown(type=tax_type, rate=rate, amount=tax_amount))
            fields[f"tax.breakdown.{len(breakdown) - 1}"] = _field(
                page, line, tax_match.group(0).strip(), tax_amount
            )

    if "tax.total" not in fields and breakdown:
        # Derive from the stated breakdown only; never invent a zero.
        total = sum((row.amount for row in breakdown), Decimal("0"))
        first_page = pages[0] if pages else None
        if first_page is not None and first_page.lines:
            fields["tax.total"] = _field(first_page, first_page.lines[0], str(total), total)

    return fields, breakdown


def _header_columns(line: PageLine) -> dict[str, float] | None:
    lowered = [word.text.strip().lower().strip(".:") for word in line.words]
    columns: dict[str, float] = {}

    for key, keywords in _COLUMN_KEYWORDS.items():
        for keyword in keywords:
            parts = keyword.split()
            for index in range(len(lowered) - len(parts) + 1):
                if lowered[index : index + len(parts)] == parts:
                    columns[key] = line.words[index].bbox[0]
                    break
            if key in columns:
                break

    required = {"description", "quantity"}
    if not required.issubset(columns):
        return None
    if not ({"unit_price", "line_total"} & set(columns)):
        return None
    if len(columns) < 4:
        return None
    return columns


def _assign_columns(words: list[PageWord], columns: dict[str, float]) -> dict[str, list[PageWord]]:
    ordered = sorted(columns.items(), key=lambda item: item[1])
    cells: dict[str, list[PageWord]] = {key: [] for key in columns}
    for word in words:
        chosen = ordered[0][0]
        for key, x0 in ordered:
            if word.bbox[0] + 5.0 >= x0:
                chosen = key
            else:
                break
        cells[chosen].append(word)
    return cells


def _cell_text(words: list[PageWord]) -> str:
    return " ".join(word.text for word in sorted(words, key=lambda word: word.bbox[0])).strip()


def _line_confidence(words: list[PageWord], fallback: float) -> float:
    if not words:
        return fallback
    return min(word.confidence for word in words)


def _build_line(
    cells: dict[str, list[PageWord]],
    line: PageLine,
    page: DocumentPage,
    line_number: int,
) -> tuple[LineItem, dict[str, FieldMatch]] | None:
    description = _cell_text(cells.get("description", []))
    sku = _cell_text(cells.get("sku", [])) or None
    quantity = parse_decimal(_cell_text(cells.get("quantity", [])))
    unit = normalise_unit(_cell_text(cells.get("unit", [])))
    unit_price = parse_decimal(_cell_text(cells.get("unit_price", [])))
    tax_rate = parse_percentage(_cell_text(cells.get("tax_rate", [])))
    tax_amount = parse_decimal(_cell_text(cells.get("tax_amount", [])))
    line_total = parse_decimal(_cell_text(cells.get("line_total", [])))

    if not description and quantity is None and line_total is None:
        return None
    if quantity is None and unit_price is None and line_total is None:
        return None

    item = LineItem(
        description=description or None,
        sku=sku,
        quantity=quantity,
        unit=unit,
        unit_price=unit_price,
        tax_rate=tax_rate,
        tax_amount=tax_amount,
        line_total=line_total,
    )

    evidence: dict[str, FieldMatch] = {}
    for key, value, raw in (
        ("description", item.description, description),
        ("sku", item.sku, sku or ""),
        ("quantity", item.quantity, _cell_text(cells.get("quantity", []))),
        ("unit", item.unit, _cell_text(cells.get("unit", []))),
        ("unit_price", item.unit_price, _cell_text(cells.get("unit_price", []))),
        ("tax_rate", item.tax_rate, _cell_text(cells.get("tax_rate", []))),
        ("tax_amount", item.tax_amount, _cell_text(cells.get("tax_amount", []))),
        ("line_total", item.line_total, _cell_text(cells.get("line_total", []))),
    ):
        if value is None:
            continue
        words = cells.get(key, [])
        evidence[f"line_items[{line_number}].{key}"] = FieldMatch(
            raw=raw or str(value),
            value=value,
            page=page.page_number,
            bbox=_cell_bbox(words, line.bbox),
            confidence=_line_confidence(words, line.confidence),
            method=page.method,
        )
    return item, evidence


def extract_line_items(
    pages: list[DocumentPage],
) -> tuple[list[LineItem], dict[str, FieldMatch]]:
    """Extract line items from a table header, with a textual fallback."""
    items: list[LineItem] = []
    evidence: dict[str, FieldMatch] = {}

    for page in pages:
        for index, line in enumerate(page.lines):
            columns = _header_columns(line)
            if columns is None:
                continue

            for row in page.lines[index + 1 :]:
                if not row.text.strip():
                    continue
                if _ROW_STOP.search(row.text.strip()):
                    break
                if _header_columns(row) is not None:
                    continue
                cells = _assign_columns(list(row.words), columns)
                built = _build_line(cells, row, page, len(items))
                if built is None:
                    continue
                item, row_evidence = built
                items.append(item)
                evidence.update(row_evidence)
            if items:
                return items, evidence

    # Fallback for simple, whitespace-separated rows.
    for page in pages:
        for line in page.lines:
            match = _FALLBACK_LINE_RE.match(line.text.strip())
            if match is None:
                continue
            item = LineItem(
                description=match.group("description").strip(),
                quantity=parse_decimal(match.group("quantity")),
                unit=normalise_unit(match.group("unit")),
                unit_price=parse_decimal(match.group("unit_price")),
                tax_rate=parse_percentage(match.group("tax_rate")),
                tax_amount=parse_decimal(match.group("tax_amount")),
                line_total=parse_decimal(match.group("line_total")),
            )
            if item.quantity is None or item.line_total is None:
                continue
            items.append(item)
            for key in ("quantity", "unit", "unit_price", "tax_rate", "tax_amount", "line_total"):
                value = getattr(item, key)
                if value is not None:
                    evidence[f"line_items[{len(items) - 1}].{key}"] = FieldMatch(
                        raw=match.group(key),
                        value=value,
                        page=page.page_number,
                        bbox=line.bbox,
                        confidence=line.confidence,
                        method=page.method,
                    )
    return items, evidence


__all__ = [
    "detect_document_type",
    "extract_financials",
    "extract_header",
    "extract_line_items",
]
