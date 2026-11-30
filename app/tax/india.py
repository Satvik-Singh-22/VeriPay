"""India GST rules behind a small tax-rule interface.

The rules are pure: they inspect the canonical invoice values and return facts
about GSTIN validity and tax-split consistency. They never decide an outcome.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from app.contracts.invoice import CanonicalInvoice, TaxBreakdown
from app.tax.gstin import validate_gstin


@dataclass(frozen=True)
class TaxIssue:
    """A single GST validation fact."""

    code: str
    message: str
    inputs: dict[str, str]


class TaxRule(Protocol):
    """Interface for a tax regime."""

    name: str

    def validate(self, invoice: CanonicalInvoice) -> list[TaxIssue]:
        """Return GST issues for *invoice*, empty when valid."""
        ...


def _by_type(breakdown: list[TaxBreakdown], tax_type: str) -> list[TaxBreakdown]:
    return [row for row in breakdown if row.type.upper() == tax_type]


class IndiaGSTRule:
    """GSTIN and CGST/SGST/IGST consistency checks for India."""

    name = "india_gst"

    def __init__(self, *, checksum_required: bool = True) -> None:
        self._checksum_required = checksum_required

    def validate_gstin(self, value: str | None) -> list[TaxIssue]:
        ok, reason = validate_gstin(value, checksum=self._checksum_required)
        if ok:
            return []
        if reason == "missing":
            return []
        return [
            TaxIssue(
                code="GSTIN_INVALID",
                message=f"GSTIN failed {reason} validation",
                inputs={"reason": reason or "unknown"},
            )
        ]

    def validate_tax_split(
        self,
        breakdown: list[TaxBreakdown],
        declared_total: Decimal | None,
        *,
        tolerance: Decimal,
    ) -> list[TaxIssue]:
        issues: list[TaxIssue] = []
        if not breakdown:
            return issues

        cgst = _by_type(breakdown, "CGST")
        sgst = _by_type(breakdown, "SGST")
        igst = _by_type(breakdown, "IGST")

        if igst and (cgst or sgst):
            issues.append(
                TaxIssue(
                    code="TAX_SPLIT_INCONSISTENT",
                    message="IGST cannot be combined with CGST or SGST",
                    inputs={"types": "IGST+CGST/SGST"},
                )
            )

        if bool(cgst) != bool(sgst):
            issues.append(
                TaxIssue(
                    code="TAX_SPLIT_INCONSISTENT",
                    message="CGST and SGST must appear together",
                    inputs={"cgst": str(bool(cgst)).lower(), "sgst": str(bool(sgst)).lower()},
                )
            )

        if cgst and sgst and cgst[0].rate != sgst[0].rate:
            issues.append(
                TaxIssue(
                    code="TAX_SPLIT_INCONSISTENT",
                    message="CGST and SGST rates must match",
                    inputs={"cgst_rate": str(cgst[0].rate), "sgst_rate": str(sgst[0].rate)},
                )
            )

        if declared_total is not None:
            component_sum = sum((row.amount for row in breakdown), Decimal("0"))
            difference = abs(component_sum - declared_total)
            if difference > tolerance:
                issues.append(
                    TaxIssue(
                        code="TAX_TOTAL_MISMATCH",
                        message="tax components do not sum to the declared tax total",
                        inputs={
                            "component_sum": str(component_sum),
                            "declared_total": str(declared_total),
                            "difference": str(difference),
                        },
                    )
                )
        return issues

    def validate(self, invoice: CanonicalInvoice) -> list[TaxIssue]:
        issues = self.validate_gstin(invoice.vendor.tax_id)
        if invoice.tax is not None:
            issues.extend(
                self.validate_tax_split(
                    invoice.tax.breakdown,
                    invoice.tax.total,
                    tolerance=Decimal("0.01"),
                )
            )
        return issues


__all__ = ["IndiaGSTRule", "TaxIssue", "TaxRule"]
