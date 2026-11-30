"""Vendor evidence gathering (T2.1).

Produces facts only: alias resolution, status, tax-id match, bank-detail
comparison, vendor-vs-PO vendor comparison. Never a verdict.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.evidence import VendorEvidence
from app.contracts.invoice import CanonicalInvoice
from app.db.models import Vendor, VendorAlias
from app.normalisation.names import normalise_vendor_name, vendor_name_key


async def gather_vendor_evidence(
    session: AsyncSession,
    invoice: CanonicalInvoice,
) -> VendorEvidence:
    evidence = VendorEvidence()
    name = invoice.vendor.name
    key = vendor_name_key(name)
    if key is None:
        evidence.is_unknown = True
        return evidence

    # Alias resolution first.
    alias_row = None
    stmt = select(VendorAlias).where(VendorAlias.alias_normalised == key)
    alias_row = (await session.execute(stmt)).scalar_one_or_none()

    vendor = None
    match_basis = None
    if alias_row is not None:
        vendor = await session.get(Vendor, alias_row.vendor_id)
        match_basis = "alias"
    else:
        # Exact legal-name match (normalised) without an alias is acceptable
        # only when the normalised names are identical.
        normalised_invoice_name = normalise_vendor_name(name)
        stmt = select(Vendor)
        vendors = list((await session.execute(stmt)).scalars().all())
        for v in vendors:
            vv: Any = v
            if normalise_vendor_name(vv.legal_name) == normalised_invoice_name:
                vendor = vv
                match_basis = "exact"
                break
                vendor = v
                match_basis = "exact"
                break

    if vendor is None:
        evidence.is_unknown = True
        return evidence

    evidence.matched_vendor_id = vendor.vendor_id
    evidence.matched_vendor_name = vendor.legal_name
    evidence.match_basis = match_basis
    evidence.status = vendor.status

    # Tax ID comparison.
    if invoice.vendor.tax_id and vendor.tax_id:
        evidence.tax_id_match = (
            invoice.vendor.tax_id.strip().upper() == vendor.tax_id.strip().upper()
        )
    elif invoice.vendor.tax_id or vendor.tax_id:
        # One side present, the other missing -> treat as mismatch only if both
        # sides actually carry a value; otherwise unknown (None).
        evidence.tax_id_match = None
    else:
        evidence.tax_id_match = None

    # Bank details comparison.
    if invoice.vendor.bank_account and vendor.bank_account_hash:
        if invoice.vendor.bank_account != vendor.bank_account_hash:
            evidence.bank_details_changed = True

    return evidence


def vendor_po_mismatch(evidence_vendor_id: str | None, po_vendor_id: str | None) -> bool:
    """Helper used when PO evidence is gathered: vendor differs after alias resolution."""
    if evidence_vendor_id is None or po_vendor_id is None:
        return False
    return evidence_vendor_id != po_vendor_id
