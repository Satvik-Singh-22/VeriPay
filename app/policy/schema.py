"""Pydantic v2 schema and validation for VeriPay policy configuration (Spec section 4)."""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.contracts.invoice import DocumentType, resolve_field_path
from app.contracts.reason_codes import REASON_CODES
from app.contracts.statuses import InvoiceStatus

RuleSeverity = Literal["review", "reject"]
_VALID_RULE_SEVERITIES: tuple[str, str] = ("review", "reject")


def _validate_field_paths(paths: list[str]) -> list[str]:
    if not paths:
        raise ValueError("must contain at least one field path")
    seen: set[str] = set()
    for path in paths:
        if path in seen:
            raise ValueError(f"duplicate field path {path!r}")
        try:
            resolve_field_path(path)
        except ValueError as exc:
            raise ValueError(f"invalid field path {path!r}: {exc}") from exc
        seen.add(path)
    return paths


class ConfidencePolicy(BaseModel):
    """Confidence thresholds and critical field list for extracted invoice fields."""

    model_config = ConfigDict(extra="forbid")

    accept_at_or_above: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)
    review_band_low: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)
    critical_fields: list[str]

    @model_validator(mode="after")
    def _validate_band_order(self) -> ConfidencePolicy:
        if self.review_band_low >= self.accept_at_or_above:
            raise ValueError(
                "review_band_low must be strictly less than accept_at_or_above"
            )
        return self

    @field_validator("critical_fields")
    @classmethod
    def _validate_critical_fields(cls, value: list[str]) -> list[str]:
        return _validate_field_paths(value)


class TolerancePair(BaseModel):
    """Absolute and percentage tolerance thresholds for auto-approval."""

    model_config = ConfigDict(extra="forbid")

    auto_approve_abs: Decimal = Field(ge=Decimal(0), allow_inf_nan=False)
    auto_approve_pct: Decimal = Field(ge=Decimal(0), allow_inf_nan=False)


class InvoiceTotalTolerance(TolerancePair):
    """Invoice-total tolerance plus the high-severity variance threshold."""

    high_severity_pct: Decimal = Field(ge=Decimal(0), allow_inf_nan=False)

    @model_validator(mode="after")
    def _validate_high_severity_order(self) -> InvoiceTotalTolerance:
        if self.high_severity_pct < self.auto_approve_pct:
            raise ValueError(
                "high_severity_pct must be greater than or equal to auto_approve_pct"
            )
        return self


class TolerancesPolicy(BaseModel):
    """Financial and quantity tolerance thresholds."""

    model_config = ConfigDict(extra="forbid")

    invoice_total_vs_expected: InvoiceTotalTolerance
    unit_price_vs_po: TolerancePair
    line_arithmetic_abs: Decimal = Field(ge=Decimal(0), allow_inf_nan=False)
    invoice_arithmetic_abs: Decimal = Field(ge=Decimal(0), allow_inf_nan=False)
    quantity_over_remaining_pct: Decimal = Field(ge=Decimal(0), allow_inf_nan=False)
    cumulative_over_po_value: Decimal = Field(ge=Decimal(0), allow_inf_nan=False)


class PoMatchingWeights(BaseModel):
    """Feature weights used when scoring candidate purchase orders."""

    model_config = ConfigDict(extra="forbid")

    sku: float = Field(ge=0.0, allow_inf_nan=False)
    description: float = Field(ge=0.0, allow_inf_nan=False)
    quantity: float = Field(ge=0.0, allow_inf_nan=False)
    unit_price: float = Field(ge=0.0, allow_inf_nan=False)
    date_proximity: float = Field(ge=0.0, allow_inf_nan=False)
    total_amount: float = Field(ge=0.0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _validate_weights_sum(self) -> PoMatchingWeights:
        total = math.fsum(
            [
                self.sku,
                self.description,
                self.quantity,
                self.unit_price,
                self.date_proximity,
                self.total_amount,
            ]
        )
        if not math.isfinite(total) or abs(total - 1.0) > 1e-6:
            raise ValueError(f"po_matching.weights must sum to 1.0 (got {total})")
        return self


class PoMatchingPolicy(BaseModel):
    """Thresholds and feature weights for purchase-order candidate matching."""

    model_config = ConfigDict(extra="forbid")

    min_score: float = Field(gt=0.0, le=1.0, allow_inf_nan=False)
    min_lead_over_second: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    weights: PoMatchingWeights


class DuplicatesPolicy(BaseModel):
    """Duplicate-invoice detection configuration."""

    model_config = ConfigDict(extra="forbid")

    invoice_number_normalisation: list[str]
    consider_states: list[InvoiceStatus]

    @field_validator("consider_states")
    @classmethod
    def _validate_consider_states(cls, value: list[InvoiceStatus]) -> list[InvoiceStatus]:
        if not value:
            raise ValueError("consider_states must contain at least one invoice status")
        if len(value) != len(set(value)):
            raise ValueError("consider_states must not contain duplicates")
        return value


class ReservationsPolicy(BaseModel):
    """Provisional PO reservation settings for NEEDS_REVIEW invoices."""

    model_config = ConfigDict(extra="forbid")

    provisional_for_review: bool
    provisional_expiry_days: int = Field(gt=0)
    on_expiry: Literal["release"]


class ApprovalPolicy(BaseModel):
    """Human approval authority settings."""

    model_config = ConfigDict(extra="forbid")

    second_approver_threshold: Decimal = Field(ge=Decimal(0), allow_inf_nan=False)


class IntakePolicy(BaseModel):
    """Upload intake limits."""

    model_config = ConfigDict(extra="forbid")

    max_file_mb: int = Field(gt=0)


class DocumentProcessingPolicy(BaseModel):
    """Thresholds for PDF page classification and OCR rendering."""

    model_config = ConfigDict(extra="forbid")

    min_native_chars_per_page: int = Field(ge=0)
    min_native_words_per_page: int = Field(ge=0)
    render_dpi: int = Field(ge=72, le=600)


class ValidationPolicy(BaseModel):
    """Field-validation limits that are not financial tolerances."""

    model_config = ConfigDict(extra="forbid")

    invoice_date_max_future_days: int = Field(ge=0)
    invoice_date_max_age_days: int = Field(ge=0)
    gstin_checksum_required: bool


class RulesPolicy(BaseModel):
    """Per-rule severity overrides ('review' or 'reject')."""

    model_config = ConfigDict(extra="allow")

    VENDOR_BLOCKED: RuleSeverity = "reject"
    PO_CANCELLED: RuleSeverity = "reject"
    DUPLICATE_CONFIRMED: RuleSeverity = "reject"

    @model_validator(mode="after")
    def _validate_extra_severities(self) -> RulesPolicy:
        if self.model_extra:
            for rule_id, severity in self.model_extra.items():
                if rule_id not in REASON_CODES:
                    raise ValueError(
                        f"Unknown rule id {rule_id!r}; expected a Spec s5 reason code"
                    )
                if not isinstance(severity, str) or severity not in _VALID_RULE_SEVERITIES:
                    raise ValueError(
                        f"Invalid severity {severity!r} for rule {rule_id!r}; "
                        "expected 'review' or 'reject'"
                    )
        return self

    def severity_for(self, rule_id: str) -> RuleSeverity:
        """Return configured severity for rule_id, defaulting to 'review'."""
        if rule_id in type(self).model_fields:
            return cast(RuleSeverity, getattr(self, rule_id))
        if self.model_extra and rule_id in self.model_extra:
            return cast(RuleSeverity, self.model_extra[rule_id])
        return "review"


class Policy(BaseModel):
    """Versioned VeriPay policy model matching policy/policy.yaml."""

    model_config = ConfigDict(extra="forbid")

    policy_version: int = Field(ge=1)
    confidence: ConfidencePolicy
    required_fields: list[str]
    supported_document_types: list[DocumentType]
    tolerances: TolerancesPolicy
    po_matching: PoMatchingPolicy
    duplicates: DuplicatesPolicy
    reservations: ReservationsPolicy
    approval: ApprovalPolicy
    intake: IntakePolicy
    document_processing: DocumentProcessingPolicy
    validation: ValidationPolicy
    rules: RulesPolicy

    @field_validator("required_fields")
    @classmethod
    def _validate_required_fields(cls, value: list[str]) -> list[str]:
        return _validate_field_paths(value)

    @field_validator("supported_document_types")
    @classmethod
    def _validate_supported_document_types(
        cls, value: list[DocumentType]
    ) -> list[DocumentType]:
        if not value:
            raise ValueError("supported_document_types must contain at least one type")
        if len(value) != len(set(value)):
            raise ValueError("supported_document_types must not contain duplicates")
        return value


__all__ = [
    "ApprovalPolicy",
    "ConfidencePolicy",
    "DocumentProcessingPolicy",
    "DuplicatesPolicy",
    "IntakePolicy",
    "InvoiceTotalTolerance",
    "PoMatchingPolicy",
    "PoMatchingWeights",
    "Policy",
    "ReservationsPolicy",
    "RuleSeverity",
    "RulesPolicy",
    "TolerancePair",
    "TolerancesPolicy",
    "ValidationPolicy",
]
