"""Field-level validation and GST checks for extracted invoices.

These checks produce facts with Spec s5 reason codes. They do not decide an
outcome; the pure decision engine in M2 consumes the same facts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal

from app.contracts.invoice import CanonicalInvoice
from app.policy.schema import Policy
from app.tax.gstin import validate_gstin
from app.tax.india import IndiaGSTRule

FindingStatus = Literal["passed", "failed", "skipped"]


@dataclass(frozen=True)
class ValidationFinding:
    """One validation fact, shaped like a future decision finding."""

    rule_id: str
    status: FindingStatus
    severity: str | None
    reason_code: str | None
    inputs: dict[str, Any] = field(default_factory=dict)
    message: str | None = None


def _concrete_paths(path: str, line_count: int) -> list[str]:
    if "[]" not in path:
        return [path]
    prefix, suffix = path.split("[]", 1)
    if prefix != "line_items.":
        return []
    return [f"line_items[{index}]{suffix}" for index in range(line_count)]


def _get_path(invoice: CanonicalInvoice, path: str) -> Any:
    if path.startswith("vendor."):
        return getattr(invoice.vendor, path.split(".", 1)[1], None)
    if path.startswith("line_items[") and "]." in path:
        index_text, field_name = path[len("line_items[") :].split("].", 1)
        index = int(index_text)
        if index >= len(invoice.line_items):
            return None
        return getattr(invoice.line_items[index], field_name, None)
    return getattr(invoice, path, None)


def _severity(policy: Policy, reason_code: str | None) -> str | None:
    if reason_code is None:
        return None
    return policy.rules.severity_for(reason_code)


def _finding(
    policy: Policy,
    rule_id: str,
    *,
    failed: bool,
    reason_code: str | None,
    inputs: dict[str, Any] | None = None,
    message: str | None = None,
) -> ValidationFinding:
    return ValidationFinding(
        rule_id=rule_id,
        status="failed" if failed else "passed",
        severity=_severity(policy, reason_code) if failed else None,
        reason_code=reason_code if failed else None,
        inputs=inputs or {},
        message=message,
    )


def _evidence_finding(
    invoice: CanonicalInvoice,
    policy: Policy,
    path: str,
    *,
    required: bool,
) -> ValidationFinding | None:
    value = _get_path(invoice, path)
    evidence = invoice.field_evidence.get(path)
    low = policy.confidence.review_band_low

    if value is not None:
        if evidence is None:
            return _finding(
                policy,
                "CRITICAL_FIELD_CONFIDENCE",
                failed=True,
                reason_code="FIELD_LOW_CONFIDENCE",
                inputs={"field": path, "reason": "no_evidence"},
                message=f"{path} has no source evidence",
            )
        if not evidence.source_verified:
            return _finding(
                policy,
                "CRITICAL_FIELD_CONFIDENCE",
                failed=True,
                reason_code="FIELD_LOW_CONFIDENCE",
                inputs={"field": path, "reason": "source_unverified"},
                message=f"{path} could not be verified against the source",
            )
        if evidence.confidence < low:
            return _finding(
                policy,
                "CRITICAL_FIELD_CONFIDENCE",
                failed=True,
                reason_code="FIELD_LOW_CONFIDENCE",
                inputs={"field": path, "confidence": evidence.confidence},
                message=f"{path} confidence is below the review threshold",
            )
        return _finding(
            policy,
            "CRITICAL_FIELD_CONFIDENCE",
            failed=False,
            reason_code=None,
            inputs={"field": path, "confidence": evidence.confidence},
        )

    if evidence is not None and evidence.method == "missing":
        if not required:
            return None
        return _finding(
            policy,
            "REQUIRED_FIELD",
            failed=True,
            reason_code="FIELD_MISSING",
            inputs={"field": path},
            message=f"required field {path} is missing",
        )

    if not required:
        if evidence is not None and (
            not evidence.source_verified or evidence.confidence < low
        ):
            return _finding(
                policy,
                "CRITICAL_FIELD_CONFIDENCE",
                failed=True,
                reason_code="FIELD_LOW_CONFIDENCE",
                inputs={"field": path, "reason": "missing_after_confidence"},
                message=f"{path} was treated as missing",
            )
        return None

    if evidence is not None and (
        not evidence.source_verified or evidence.confidence < low
    ):
        return _finding(
            policy,
            "CRITICAL_FIELD_CONFIDENCE",
            failed=True,
            reason_code="FIELD_LOW_CONFIDENCE",
            inputs={"field": path, "confidence": evidence.confidence},
            message=f"{path} is missing or unverified",
        )
    return _finding(
        policy,
        "REQUIRED_FIELD",
        failed=True,
        reason_code="FIELD_MISSING",
        inputs={"field": path},
        message=f"required field {path} is missing",
    )


def _validate_dates(
    invoice: CanonicalInvoice, policy: Policy, today: date
) -> list[ValidationFinding]:
    findings: list[ValidationFinding] = []
    value = invoice.invoice_date
    if value is None:
        return findings

    earliest = today - timedelta(days=policy.validation.invoice_date_max_age_days)
    latest = today + timedelta(days=policy.validation.invoice_date_max_future_days)
    if value < earliest or value > latest:
        findings.append(
            _finding(
                policy,
                "DATE_SANE",
                failed=True,
                reason_code="FIELD_MISSING",
                inputs={
                    "field": "invoice_date",
                    "value": value.isoformat(),
                    "earliest": earliest.isoformat(),
                    "latest": latest.isoformat(),
                },
                message="invoice_date is outside the configured sane range",
            )
        )
    else:
        findings.append(
            _finding(
                policy,
                "DATE_SANE",
                failed=False,
                reason_code=None,
                inputs={"field": "invoice_date"},
            )
        )
    return findings


def _validate_tax(
    invoice: CanonicalInvoice, policy: Policy
) -> list[ValidationFinding]:
    findings: list[ValidationFinding] = []

    if invoice.vendor.tax_id is not None:
        ok, reason = validate_gstin(
            invoice.vendor.tax_id,
            checksum=policy.validation.gstin_checksum_required,
        )
        if ok:
            findings.append(
                _finding(
                    policy,
                    "GSTIN_VALID",
                    failed=False,
                    reason_code=None,
                    inputs={"field": "vendor.tax_id"},
                )
            )
        else:
            findings.append(
                _finding(
                    policy,
                    "GSTIN_VALID",
                    failed=True,
                    reason_code="TAX_INVALID",
                    inputs={"field": "vendor.tax_id", "reason": reason or "invalid"},
                    message=f"vendor tax id failed {reason} validation",
                )
            )

    rule = IndiaGSTRule(
        checksum_required=policy.validation.gstin_checksum_required
    )
    if invoice.tax is not None and invoice.tax.breakdown:
        issues = rule.validate_tax_split(
            invoice.tax.breakdown,
            invoice.tax.total,
            tolerance=policy.tolerances.invoice_arithmetic_abs,
        )
        for issue in issues:
            findings.append(
                _finding(
                    policy,
                    "TAX_SPLIT",
                    failed=True,
                    reason_code="TAX_INVALID",
                    inputs={"issue": issue.code, **issue.inputs},
                    message=issue.message,
                )
            )
        if not issues:
            findings.append(
                _finding(
                    policy,
                    "TAX_SPLIT",
                    failed=False,
                    reason_code=None,
                    inputs={"breakdown_rows": len(invoice.tax.breakdown)},
                )
            )
    return findings


def _validate_line_arithmetic(
    invoice: CanonicalInvoice, policy: Policy
) -> list[ValidationFinding]:
    findings: list[ValidationFinding] = []
    tolerance = policy.tolerances.line_arithmetic_abs

    for index, line in enumerate(invoice.line_items):
        if (
            line.quantity is None
            or line.unit_price is None
            or line.line_total is None
        ):
            findings.append(
                _finding(
                    policy,
                    "LINE_ARITHMETIC",
                    failed=False,
                    reason_code=None,
                    inputs={"line": index, "status": "skipped"},
                    message="line arithmetic skipped: a required value is missing",
                )
            )
            continue

        net = line.quantity * line.unit_price - (line.discount or Decimal("0"))
        candidates = [net]
        if line.tax_amount is not None:
            candidates.append(net + line.tax_amount)

        line_total = line.line_total
        difference = min(abs(line_total - candidate) for candidate in candidates)
        expected = min(candidates, key=lambda candidate: abs(line_total - candidate))
        if difference > tolerance:
            findings.append(
                _finding(
                    policy,
                    "LINE_ARITHMETIC",
                    failed=True,
                    reason_code="ARITHMETIC_MISMATCH",
                    inputs={
                        "line": index,
                        "expected": str(expected),
                        "actual": str(line.line_total),
                        "difference": str(difference),
                    },
                    message=f"line {index} total differs by {difference}",
                )
            )
        else:
            findings.append(
                _finding(
                    policy,
                    "LINE_ARITHMETIC",
                    failed=False,
                    reason_code=None,
                    inputs={"line": index, "difference": str(difference)},
                )
            )
    return findings


def _validate_invoice_arithmetic(
    invoice: CanonicalInvoice, policy: Policy
) -> list[ValidationFinding]:
    findings: list[ValidationFinding] = []
    tolerance = policy.tolerances.invoice_arithmetic_abs

    if invoice.subtotal is not None and invoice.line_items:
        complete = all(
            line.quantity is not None and line.unit_price is not None
            for line in invoice.line_items
        )
        if complete:
            net = sum(
                (
                    line.quantity * line.unit_price - (line.discount or Decimal("0"))
                    for line in invoice.line_items
                    if line.quantity is not None and line.unit_price is not None
                ),
                Decimal("0"),
            )
            tax = sum(
                (line.tax_amount for line in invoice.line_items if line.tax_amount is not None),
                Decimal("0"),
            )
            candidates = [net]
            if tax:
                candidates.append(net + tax)
            subtotal = invoice.subtotal
            difference = min(abs(subtotal - candidate) for candidate in candidates)
            expected = min(
                candidates, key=lambda candidate: abs(subtotal - candidate)
            )
            if difference > tolerance:
                findings.append(
                    _finding(
                        policy,
                        "INVOICE_ARITHMETIC",
                        failed=True,
                        reason_code="ARITHMETIC_MISMATCH",
                        inputs={
                            "component": "subtotal",
                            "expected": str(expected),
                            "actual": str(invoice.subtotal),
                            "difference": str(difference),
                        },
                        message=f"subtotal differs by {difference}",
                    )
                )
            else:
                findings.append(
                    _finding(
                        policy,
                        "INVOICE_ARITHMETIC",
                        failed=False,
                        reason_code=None,
                        inputs={"component": "subtotal", "difference": str(difference)},
                    )
                )

    if invoice.subtotal is not None and invoice.grand_total is not None:
        base = (
            invoice.subtotal
            - (invoice.discount or Decimal("0"))
            + (invoice.shipping or Decimal("0"))
        )
        tax = invoice.tax.total if invoice.tax is not None and invoice.tax.total else Decimal("0")
        candidates = [base]
        if tax:
            candidates.append(base + tax)
        grand_total = invoice.grand_total
        difference = min(abs(grand_total - candidate) for candidate in candidates)
        expected = min(
            candidates, key=lambda candidate: abs(grand_total - candidate)
        )
        if difference > tolerance:
            findings.append(
                _finding(
                    policy,
                    "INVOICE_ARITHMETIC",
                    failed=True,
                    reason_code="ARITHMETIC_MISMATCH",
                    inputs={
                        "component": "grand_total",
                        "expected": str(expected),
                        "actual": str(invoice.grand_total),
                        "difference": str(difference),
                    },
                    message=f"grand total differs by {difference}",
                )
            )
        else:
            findings.append(
                _finding(
                    policy,
                    "INVOICE_ARITHMETIC",
                    failed=False,
                    reason_code=None,
                    inputs={"component": "grand_total", "difference": str(difference)},
                )
            )

    return findings


def validate_invoice(
    invoice: CanonicalInvoice,
    policy: Policy,
    *,
    today: date | None = None,
) -> list[ValidationFinding]:
    """Return validation findings for *invoice* using the active policy."""
    findings: list[ValidationFinding] = []

    supported = invoice.document_type in policy.supported_document_types
    findings.append(
        _finding(
            policy,
            "DOCUMENT_TYPE_SUPPORTED",
            failed=not supported,
            reason_code=None if supported else "DOC_TYPE_UNSUPPORTED",
            inputs={"document_type": invoice.document_type},
            message=None if supported else "document type is not supported",
        )
    )

    for path in policy.required_fields:
        finding = _evidence_finding(invoice, policy, path, required=True)
        if finding is not None:
            findings.append(finding)

    for path in policy.confidence.critical_fields:
        for concrete in _concrete_paths(path, len(invoice.line_items)):
            if concrete in policy.required_fields:
                continue
            finding = _evidence_finding(invoice, policy, concrete, required=False)
            if finding is not None:
                findings.append(finding)

    findings.extend(_validate_dates(invoice, policy, today or date.today()))
    findings.extend(_validate_tax(invoice, policy))
    findings.extend(_validate_line_arithmetic(invoice, policy))
    findings.extend(_validate_invoice_arithmetic(invoice, policy))
    return findings


__all__ = ["FindingStatus", "ValidationFinding", "validate_invoice"]
