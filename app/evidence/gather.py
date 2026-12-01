"""Assemble the evidence bundle for one invoice extraction.

Shared by the pipeline ``evidence_gathered``/``decided`` stages and by the
review re-run path, so a human correction is evaluated with exactly the same
facts as a machine extraction.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.evidence import Evidence
from app.contracts.invoice import CanonicalInvoice
from app.db.models import Extraction, Invoice, PurchaseOrder
from app.db.repositories import ExtractionRepository
from app.evidence.duplicates import gather_duplicates
from app.evidence.po_candidates import gather_po_candidates
from app.evidence.reservations import compute_remaining
from app.evidence.vendors import gather_vendor_evidence
from app.policy.schema import Policy


class EvidenceBuildError(RuntimeError):
    """The invoice has no usable extraction to gather evidence for."""


@dataclass(frozen=True)
class EvidenceBundle:
    """Canonical invoice, its extraction row and the gathered evidence."""

    canonical: CanonicalInvoice
    extraction: Extraction
    evidence: Evidence


async def build_evidence(
    session: AsyncSession,
    invoice: Invoice,
    policy: Policy,
    *,
    extraction: Extraction | None = None,
) -> EvidenceBundle:
    """Gather vendor, PO, duplicate and balance evidence for an invoice."""
    record = extraction
    if record is None:
        if invoice.current_extraction_id is None:
            raise EvidenceBuildError("no current extraction")
        record = await ExtractionRepository(session).get(invoice.current_extraction_id)
    if record is None:
        raise EvidenceBuildError("current extraction is missing")

    canonical = CanonicalInvoice.model_validate(record.canonical_json)

    vendor_ev = await gather_vendor_evidence(session, canonical)
    po_ev = await gather_po_candidates(
        session,
        canonical,
        vendor_ev.matched_vendor_id,
        policy,
        invoice_id=invoice.invoice_id,
        extraction_id=record.extraction_id,
    )

    if vendor_ev.matched_vendor_id and po_ev.selected_po:
        po = await session.get(PurchaseOrder, po_ev.selected_po)
        if po is not None and po.vendor_id != vendor_ev.matched_vendor_id:
            po_ev.vendor_mismatch = True
            vendor_ev.vendor_po_mismatch = True

    dup_ev = await gather_duplicates(
        session,
        canonical,
        invoice_id=invoice.invoice_id,
        file_sha256=invoice.file_sha256,
    )

    if po_ev.selected_po:
        amount, qty = await compute_remaining(session, po_ev.selected_po)
        po_ev.remaining_amount = amount
        po_ev.remaining_qty = qty

    evidence = Evidence(vendor=vendor_ev, po=po_ev, duplicates=dup_ev)
    evidence.file_sha256 = invoice.file_sha256
    evidence.invoice_date = canonical.invoice_date
    return EvidenceBundle(canonical=canonical, extraction=record, evidence=evidence)


__all__ = ["EvidenceBuildError", "EvidenceBundle", "build_evidence"]
