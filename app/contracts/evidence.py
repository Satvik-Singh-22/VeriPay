"""Evidence contracts: neutral fact bundles produced by app.evidence and consumed by app.decision.

This module is deliberately neutral: it must not import any application layer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, cast


@dataclass
class VendorEvidence:
    matched_vendor_id: str | None = None
    matched_vendor_name: str | None = None
    match_basis: str | None = None  # "alias" | "exact" | None
    status: str | None = None  # approved | pending | blocked | None
    tax_id_match: bool | None = None
    bank_details_changed: bool = False
    vendor_po_mismatch: bool = False
    is_unknown: bool = False


@dataclass
class POCandidate:
    po_number: str
    score: float
    breakdown: dict[str, float] = field(default_factory=dict)
    rank: int = 0
    selected: bool = False
    selection_basis: str | None = None  # exact | inferred | human


@dataclass
class POEvidence:
    po_number_on_invoice: str | None = None
    exact_match: bool = False
    candidates: list[POCandidate] = field(default_factory=list)
    selected_po: str | None = None
    selection_basis: str | None = None
    po_status: str | None = None
    po_currency: str | None = None
    po_total_value: Decimal | None = None
    po_tax_basis: str | None = None
    po_lines: list[dict[str, Any]] = field(default_factory=list)
    vendor_mismatch: bool = False
    remaining_amount: Decimal | None = None
    remaining_qty: Decimal | None = None
    multiple_referenced: bool = False
    ambiguous: bool = False


@dataclass
class DuplicateHit:
    invoice_id: str
    classification: str  # exact | likely | number_reuse | possible
    matched_fields: list[str] = field(default_factory=list)


@dataclass
class DuplicateEvidence:
    hits: list[DuplicateHit] = field(default_factory=list)


@dataclass
class BalanceEvidence:
    remaining_amount: Decimal | None = None
    remaining_qty: Decimal | None = None


@dataclass
class Evidence:
    vendor: VendorEvidence = field(default_factory=VendorEvidence)
    po: POEvidence = field(default_factory=POEvidence)
    duplicates: DuplicateEvidence = field(default_factory=DuplicateEvidence)
    invoice_date: date | None = None
    file_sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        def _jsonable(value: Any) -> Any:
            if isinstance(value, Decimal):
                return str(value)
            if isinstance(value, date):
                return value.isoformat()
            if isinstance(value, dict):
                return {key: _jsonable(item) for key, item in value.items()}
            if isinstance(value, (list, tuple)):
                return [_jsonable(item) for item in value]
            return value

        return cast(
            dict[str, Any],
            _jsonable(
                {
                "vendor": self.vendor.__dict__,
                "po": {
                    **{k: v for k, v in self.po.__dict__.items() if k != "candidates"},
                    "candidates": [c.__dict__ for c in self.po.candidates],
                },
                "duplicates": {"hits": [h.__dict__ for h in self.duplicates.hits]},
                "invoice_date": self.invoice_date.isoformat() if self.invoice_date else None,
                    "file_sha256": self.file_sha256,
                }
            ),
        )
