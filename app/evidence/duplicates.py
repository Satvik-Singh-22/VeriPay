"""Duplicate invoice detection (T2.3)."""

from __future__ import annotations

from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.evidence import DuplicateEvidence, DuplicateHit
from app.contracts.invoice import CanonicalInvoice
from app.db.models import Extraction, Invoice
from app.normalisation.invoice_number import invoice_number_key as normalise_invoice_number
from app.normalisation.names import vendor_name_key


def _vendor_key(inv: CanonicalInvoice) -> str | None:
    return vendor_name_key(inv.vendor.name)


def _number_key(inv: CanonicalInvoice) -> str | None:
    return normalise_invoice_number(inv.invoice_number)


async def gather_duplicates(
    session: AsyncSession,
    invoice: CanonicalInvoice,
    *,
    invoice_id: str | None = None,
    file_sha256: str | None = None,
) -> DuplicateEvidence:
    evidence = DuplicateEvidence()
    current_vendor_key = _vendor_key(invoice)
    current_number_key = _number_key(invoice)
    current_total = invoice.grand_total
    current_date = invoice.invoice_date
    current_currency = invoice.currency
    current_po = invoice.po_number

    stmt = select(Invoice)
    invoices = list((await session.execute(stmt)).scalars().all())
    for other in invoices:
        if invoice_id is not None and other.invoice_id == invoice_id:
            continue
        # consider processed / approved / pending-review invoices
        if other.status not in {"approved", "decided", "in_review", "resolved"}:
            continue
        # load latest extraction
        estmt = (
            select(Extraction)
            .where(Extraction.invoice_id == other.invoice_id)
            .order_by(Extraction.version.desc())
            .limit(1)
        )
        extraction = (await session.execute(estmt)).scalar_one_or_none()
        if extraction is None:
            continue
        try:
            other_inv = CanonicalInvoice.model_validate(extraction.canonical_json)
        except Exception:
            continue

        other_vendor_key = _vendor_key(other_inv)
        if (
            current_vendor_key is None
            or other_vendor_key is None
            or current_vendor_key != other_vendor_key
        ):
            continue

        other_number_key = _number_key(other_inv)
        other_total = other_inv.grand_total
        other_date = other_inv.invoice_date
        other_currency = other_inv.currency
        other_po = other_inv.po_number

        matched: list[str] = ["vendor"]
        # amount
        amount_same = (
            current_total is not None and other_total is not None and current_total == other_total
        )
        if amount_same:
            matched.append("amount")
        # date
        date_same = (
            current_date is not None and other_date is not None and current_date == other_date
        )
        if date_same:
            matched.append("date")
        # number
        number_same = (
            current_number_key is not None
            and other_number_key is not None
            and current_number_key == other_number_key
        )
        if number_same:
            matched.append("invoice_number")
        # currency
        currency_same = (
            current_currency is not None
            and other_currency is not None
            and current_currency == other_currency
        )
        if currency_same:
            matched.append("currency")
        # po
        po_same = current_po is not None and other_po is not None and current_po == other_po
        if po_same:
            matched.append("po")
        # hash
        hash_same = file_sha256 is not None and other.file_sha256 == file_sha256
        if hash_same:
            matched.append("file_hash")

        # classify
        classification = None
        if number_same and amount_same:
            classification = "exact"
        elif number_same and not amount_same:
            classification = "number_reuse"
        elif (not number_same) and amount_same and date_same:
            # similar number?
            sim = 0.0
            if current_number_key and other_number_key:
                sim = SequenceMatcher(None, current_number_key, other_number_key).ratio()
            if sim >= 0.6:
                classification = "likely"
            else:
                classification = "possible"
        elif amount_same:
            # A shared date alone is normal for a vendor's invoices and is not
            # evidence of a duplicate. The amount must also match.
            classification = "possible"

        if classification is None:
            continue

        evidence.hits.append(
            DuplicateHit(
                invoice_id=other.invoice_id,
                classification=classification,
                matched_fields=matched,
            )
        )

    return evidence
