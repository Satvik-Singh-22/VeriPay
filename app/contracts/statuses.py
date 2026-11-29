"""Shared invoice status names used by the DB, policy and pipeline."""

from __future__ import annotations

from typing import Literal

InvoiceStatus = Literal[
    "received",
    "typed",
    "text_extracted",
    "fields_extracted",
    "normalised",
    "evidence_gathered",
    "decided",
    "in_review",
    "resolved",
    "approved",
    "rejected",
]

INVOICE_STATUSES: frozenset[str] = frozenset(
    {
        "received",
        "typed",
        "text_extracted",
        "fields_extracted",
        "normalised",
        "evidence_gathered",
        "decided",
        "in_review",
        "resolved",
        "approved",
        "rejected",
    }
)

__all__ = ["INVOICE_STATUSES", "InvoiceStatus"]
