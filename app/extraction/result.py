"""Extraction result types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.contracts.document import BBox
from app.contracts.invoice import CanonicalInvoice


@dataclass(frozen=True)
class FieldMatch:
    """One field found in the source text, with provenance."""

    raw: str
    value: Any
    page: int
    bbox: BBox
    confidence: float
    method: str
    source_verified: bool = True


@dataclass
class ExtractionDraft:
    """Canonical invoice plus the raw matches used to build it."""

    invoice: CanonicalInvoice
    fields: dict[str, FieldMatch] = field(default_factory=dict)


__all__ = ["ExtractionDraft", "FieldMatch"]
