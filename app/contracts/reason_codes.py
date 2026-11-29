"""Stable reason codes from Spec section 5.

Policy rule overrides may only use these ids. The decision engine will emit
these codes in ``DecisionResult`` findings.
"""

from __future__ import annotations

from typing import Literal

ReasonCode = Literal[
    "INPUT_UNREADABLE_FILE",
    "EXTRACTION_FAILED",
    "FIELD_MISSING",
    "FIELD_LOW_CONFIDENCE",
    "DOC_TYPE_UNSUPPORTED",
    "VENDOR_UNKNOWN",
    "VENDOR_PENDING",
    "VENDOR_BLOCKED",
    "VENDOR_PO_MISMATCH",
    "VENDOR_TAXID_MISMATCH",
    "BANK_DETAILS_CHANGED",
    "PO_NOT_FOUND",
    "PO_AMBIGUOUS",
    "PO_MULTIPLE_REFERENCED",
    "PO_CANCELLED",
    "PO_NOT_OPEN",
    "PO_EXHAUSTED",
    "CURRENCY_MISMATCH",
    "DUPLICATE_CONFIRMED",
    "DUPLICATE_LIKELY",
    "INVOICE_NUMBER_REUSED",
    "TAX_INVALID",
    "ARITHMETIC_MISMATCH",
    "AMOUNT_VARIANCE",
    "AMOUNT_VARIANCE_HIGH",
    "QTY_EXCEEDS_REMAINING",
    "AMOUNT_EXCEEDS_REMAINING",
    "LINE_UNMATCHED",
    "ALL_CHECKS_PASSED",
]

REASON_CODES: frozenset[str] = frozenset(
    {
        "INPUT_UNREADABLE_FILE",
        "EXTRACTION_FAILED",
        "FIELD_MISSING",
        "FIELD_LOW_CONFIDENCE",
        "DOC_TYPE_UNSUPPORTED",
        "VENDOR_UNKNOWN",
        "VENDOR_PENDING",
        "VENDOR_BLOCKED",
        "VENDOR_PO_MISMATCH",
        "VENDOR_TAXID_MISMATCH",
        "BANK_DETAILS_CHANGED",
        "PO_NOT_FOUND",
        "PO_AMBIGUOUS",
        "PO_MULTIPLE_REFERENCED",
        "PO_CANCELLED",
        "PO_NOT_OPEN",
        "PO_EXHAUSTED",
        "CURRENCY_MISMATCH",
        "DUPLICATE_CONFIRMED",
        "DUPLICATE_LIKELY",
        "INVOICE_NUMBER_REUSED",
        "TAX_INVALID",
        "ARITHMETIC_MISMATCH",
        "AMOUNT_VARIANCE",
        "AMOUNT_VARIANCE_HIGH",
        "QTY_EXCEEDS_REMAINING",
        "AMOUNT_EXCEEDS_REMAINING",
        "LINE_UNMATCHED",
        "ALL_CHECKS_PASSED",
    }
)

__all__ = ["REASON_CODES", "ReasonCode"]
