"""Canonical invoice contract shared by extraction (layer 3) and decision (layer 6).

This module is deliberately neutral: it must not import any application layer.
Both ``app.extraction`` and ``app.decision`` may import it, but never each other.
"""

from __future__ import annotations

import json
import pathlib
import re
import types
from datetime import date
from decimal import Decimal
from typing import Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DocumentType = Literal["invoice", "credit_note", "debit_note", "advance", "unknown"]
ExtractionSource = Literal["machine", "human_correction"]

_CURRENCY_CODE_RE = re.compile(r"^[A-Z]{3}$")
_SCHEMA_PATH = pathlib.Path(__file__).with_name("invoice.schema.json")


class ContractModel(BaseModel):
    """Base model that rejects unknown keys from extractors."""

    model_config = ConfigDict(extra="forbid")


class FieldEvidence(ContractModel):
    """Provenance, confidence, and source-verification metadata for an extracted field."""

    confidence: float = Field(ge=0.0, le=1.0)
    page: int = Field(ge=1)
    bbox: list[float] = Field(default_factory=list)  # [x0, y0, x1, y1]
    method: str  # "parser" | "ocr" | "llm" (or engine name + version)
    source_verified: bool

    @field_validator("bbox")
    @classmethod
    def _validate_bbox(cls, value: list[float]) -> list[float]:
        if value and len(value) != 4:
            raise ValueError("bbox must be empty or contain exactly 4 numbers")
        return value


class TaxBreakdown(ContractModel):
    """Single tax component row (e.g. CGST, SGST, IGST, CESS)."""

    type: str  # "CGST" | "SGST" | "IGST" | "CESS" | other
    rate: Decimal
    amount: Decimal


class Tax(ContractModel):
    """Tax summary for an invoice. Null Tax on CanonicalInvoice means not stated, not zero."""

    total: Decimal
    breakdown: list[TaxBreakdown] = Field(default_factory=list)


class LineItem(ContractModel):
    """Single extracted invoice line item."""

    description: str | None = None
    sku: str | None = None
    quantity: Decimal | None = None  # null = not stated, 0 = stated zero
    unit: str | None = None
    unit_price: Decimal | None = None
    discount: Decimal | None = None  # null != 0
    tax_rate: Decimal | None = None
    tax_amount: Decimal | None = None
    line_total: Decimal | None = None


class Vendor(ContractModel):
    """Vendor identity block extracted from an invoice."""

    name: str | None = None
    address: str | None = None
    tax_id: str | None = None  # GSTIN
    bank_account: str | None = None  # masked/hashed


class CanonicalInvoice(ContractModel):
    """Versioned canonical representation of an extracted invoice."""

    schema_version: int = 1
    document_type: DocumentType = "invoice"
    vendor: Vendor
    invoice_number: str | None = None
    invoice_date: date | None = None  # ISO 8601 in serialised form
    due_date: date | None = None
    po_number: str | None = None
    po_number_inferred: bool = False  # True when po_number was inferred, not stated
    currency: str | None = None  # ISO 4217
    payment_terms: str | None = None
    prices_tax_inclusive: bool | None = None
    subtotal: Decimal | None = None
    discount: Decimal | None = None  # null != 0
    shipping: Decimal | None = None  # null != 0
    tax: Tax | None = None  # null != zero tax
    grand_total: Decimal | None = None
    line_items: list[LineItem] = Field(default_factory=list)
    field_evidence: dict[str, FieldEvidence] = Field(default_factory=dict)
    # extraction metadata
    extraction_id: str | None = None
    extraction_source: ExtractionSource = "machine"

    @model_validator(mode="after")
    def _validate_canonical_invoice(self) -> CanonicalInvoice:
        if self.currency is not None and _CURRENCY_CODE_RE.fullmatch(self.currency) is None:
            raise ValueError("currency must be a 3-letter uppercase alphabetic code when provided")

        # Credit notes may legitimately carry negative totals, but a normal
        # invoice may not have negative quantities or unit prices.
        if self.document_type == "invoice":
            for index, item in enumerate(self.line_items):
                if item.quantity is not None and item.quantity < 0:
                    raise ValueError(f"line_items[{index}].quantity must be >= 0 on an invoice")
                if item.unit_price is not None and item.unit_price < 0:
                    raise ValueError(f"line_items[{index}].unit_price must be >= 0 on an invoice")
        return self


def _strip_optional(annotation: Any) -> Any:
    origin = get_origin(annotation)
    if origin in (Union, types.UnionType):
        args = [arg for arg in get_args(annotation) if arg is not type(None)]
        if len(args) == 1:
            return args[0]
    return annotation


def resolve_field_path(path: str) -> Any:
    """Resolve a policy field path against the canonical schema.

    The convention is dot-separated model fields, with ``[]`` denoting every
    item of a list. Examples: ``vendor.name``, ``line_items[].quantity``.
    Raises ``ValueError`` if any segment does not exist.
    """
    if not path or path.startswith(".") or path.endswith("."):
        raise ValueError(f"invalid field path {path!r}")

    current: Any = CanonicalInvoice
    for raw_segment in path.split("."):
        is_list = raw_segment.endswith("[]")
        name = raw_segment[:-2] if is_list else raw_segment
        if not name:
            raise ValueError(f"invalid field path {path!r}")

        fields = getattr(current, "model_fields", None)
        if fields is None or name not in fields:
            raise ValueError(f"unknown field {name!r} in field path {path!r}")

        annotation = _strip_optional(fields[name].annotation)
        if is_list:
            if get_origin(annotation) is not list:
                raise ValueError(f"field {name!r} is not a list in field path {path!r}")
            item_types = get_args(annotation)
            if not item_types:
                raise ValueError(f"field {name!r} has no item type in field path {path!r}")
            current = _strip_optional(item_types[0])
        else:
            current = annotation

    return current


def export_json_schema() -> dict[str, Any]:
    """Export the JSON Schema definition for CanonicalInvoice."""
    return CanonicalInvoice.model_json_schema()


if __name__ == "__main__":
    _SCHEMA_PATH.write_text(
        json.dumps(export_json_schema(), indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Schema written to {_SCHEMA_PATH}")


__all__ = [
    "CanonicalInvoice",
    "ContractModel",
    "DocumentType",
    "ExtractionSource",
    "FieldEvidence",
    "LineItem",
    "Tax",
    "TaxBreakdown",
    "Vendor",
    "export_json_schema",
    "resolve_field_path",
]
