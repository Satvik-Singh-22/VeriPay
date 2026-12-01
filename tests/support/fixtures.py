"""Generated PDFs for the Spec s11 fixtures and the labelled metrics corpus.

The documents are built at test time so no binary fixtures are committed. The
reference data they rely on lives in ``fixtures/reference``.

``FIXTURE_BUILDERS`` maps every ``fixtures/expected/*.json`` fixture id to the
documents it contains, in the order the expected file lists them.
``CORPUS_BUILDERS`` does the same for ``fixtures/corpus/*.json``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from tests.support.pdfs import corrupt_pdf, scanned_pdf_of, text_pdf

VENDOR = "ABC Supplies Pvt Ltd"
GSTIN = "27AAAAA0000A1Z2"

OFFICE_CHAIRS = ("Office Chairs", "10", "NOS", "5000.00", "18%", "9000.00", "59000.00")
OFFICE_CHAIRS_TOTALS = (
    "Subtotal: 50,000.00",
    "CGST @ 9% 4,500.00",
    "SGST @ 9% 4,500.00",
    "Total Tax: 9,000.00",
    "Grand Total: 59,000.00",
)


def _header(
    invoice_number: str | None,
    *,
    invoice_date: str = "15/11/2026",
    po_number: str | None = None,
    vendor: str = VENDOR,
    gstin: str = GSTIN,
    currency: str = "INR",
    title: str = "Tax Invoice",
    extra_lines: Iterable[str] = (),
) -> list[str]:
    lines = [vendor, title]
    if invoice_number is not None:
        lines.append(f"Invoice No: {invoice_number}")
    lines.append(f"Invoice Date: {invoice_date}")
    if po_number is not None:
        lines.append(f"PO Number: {po_number}")
    lines.extend([f"Vendor: {vendor}", f"Currency: {currency}", f"GSTIN: {gstin}"])
    lines.extend(extra_lines)
    return lines


def invoice_pdf(
    *,
    invoice_number: str | None = "INV-1042",
    invoice_date: str = "15/11/2026",
    po_number: str | None = None,
    vendor: str = VENDOR,
    gstin: str = GSTIN,
    currency: str = "INR",
    title: str = "Tax Invoice",
    extra_lines: Iterable[str] = (),
    table_rows: Iterable[tuple[str, ...]] = (OFFICE_CHAIRS,),
    totals: Iterable[str] = OFFICE_CHAIRS_TOTALS,
) -> bytes:
    """Build one native-text invoice with the standard table layout."""
    return text_pdf(
        _header(
            invoice_number,
            invoice_date=invoice_date,
            po_number=po_number,
            vendor=vendor,
            gstin=gstin,
            currency=currency,
            title=title,
            extra_lines=extra_lines,
        ),
        table_rows=table_rows,
        totals=totals,
    )


# ---------------------------------------------------------------------------
# Spec s11 fixtures (rows 1-16)
# ---------------------------------------------------------------------------


def clean_text_exact_po() -> bytes:
    """Fixture 1: clean text invoice matched exactly to PO-50021."""
    return invoice_pdf(invoice_number="INV-1042", po_number="PO-50021")


def scanned_partly_unreadable() -> bytes:
    """Fixture 2 (edge case 1): degraded scan with no PO and no readable total."""
    source = text_pdf(
        _header("lNV-1O42", po_number=None, vendor="ABC Supplies Pvt Ltd"),
        table_rows=[OFFICE_CHAIRS],
        totals=["Subtotal: 50,000.00", "CGST @ 9% 4,500.00", "SGST @ 9% 4,500.00"],
    )
    return scanned_pdf_of(source, dpi=90)


def split_po_invoice(quantity: int, amount: int) -> bytes:
    """Fixture 3 (edge case 2): one slice of PO-100000."""
    return invoice_pdf(
        invoice_number=f"INV-SPLIT-{quantity}",
        po_number="PO-100000",
        table_rows=[
            ("Consulting services", str(quantity), "HRS", "1000.00", "0%", "0.00", f"{amount:,.2f}")
        ],
        totals=[
            f"Subtotal: {amount:,.2f}",
            "Total Tax: 0.00",
            f"Grand Total: {amount:,.2f}",
        ],
    )


def duplicate_rescan() -> bytes:
    """Fixture 4 (edge case 3): the same invoice with a differently formatted number."""
    return invoice_pdf(invoice_number="INV 1042", po_number="PO-50021")


def tax_inclusive_variance() -> bytes:
    """Fixture 5 (edge case 4): 11,802 against an expected 11,800."""
    return invoice_pdf(
        invoice_number="INV-11800",
        po_number="PO-11800",
        table_rows=[("Laptop", "1", "NOS", "10000.00", "18%", "1800.00", "11800.00")],
        totals=[
            "Subtotal: 10,000.00",
            "CGST @ 9% 900.00",
            "SGST @ 9% 900.00",
            "Total Tax: 1,800.00",
            "Grand Total: 11,802.00",
        ],
    )


def missing_invoice_number() -> bytes:
    """Fixture 6: missing invoice number."""
    return invoice_pdf(invoice_number=None, po_number="PO-50021")


def ambiguous_po() -> bytes:
    """Fixture 7: two similar open POs, none cited."""
    return invoice_pdf(
        invoice_number="INV-AMB-1",
        po_number=None,
        table_rows=[("Ergonomic Chair", "2", "NOS", "5000.00", "20%", "2000.00", "12000.00")],
        totals=[
            "Subtotal: 10,000.00",
            "CGST @ 10% 1,000.00",
            "SGST @ 10% 1,000.00",
            "Total Tax: 2,000.00",
            "Grand Total: 12,000.00",
        ],
    )


def amount_above_po() -> bytes:
    """Fixture 8: amount well above the PO."""
    return invoice_pdf(
        invoice_number="INV-8001",
        po_number="PO-50021",
        table_rows=[("Office Chairs", "10", "NOS", "6000.00", "18%", "10800.00", "70800.00")],
        totals=[
            "Subtotal: 60,000.00",
            "CGST @ 9% 5,400.00",
            "SGST @ 9% 5,400.00",
            "Total Tax: 10,800.00",
            "Grand Total: 70,800.00",
        ],
    )


def blocked_vendor() -> bytes:
    """Fixture 9: blocked vendor."""
    return invoice_pdf(
        invoice_number="INV-BLK-1",
        po_number=None,
        vendor="Blocked Components Ltd",
        gstin="07CCCCC2222C3Z8",
        table_rows=[("Component", "10", "NOS", "3000.00", "18%", "5400.00", "35400.00")],
        totals=[
            "Subtotal: 30,000.00",
            "CGST @ 9% 2,700.00",
            "SGST @ 9% 2,700.00",
            "Total Tax: 5,400.00",
            "Grand Total: 35,400.00",
        ],
    )


def cancelled_po() -> bytes:
    """Fixture 10: cancelled PO."""
    return invoice_pdf(
        invoice_number="INV-CANCEL-1",
        po_number="PO-CANCELLED",
        table_rows=[("Component", "10", "NOS", "3000.00", "0%", "0.00", "30000.00")],
        totals=[
            "Subtotal: 30,000.00",
            "Total Tax: 0.00",
            "Grand Total: 30,000.00",
        ],
    )


def bundled_line_items() -> bytes:
    """Fixture 11: several PO items billed as one bundled line."""
    return invoice_pdf(
        invoice_number="INV-11001",
        po_number="PO-50021",
        table_rows=[("Furniture package", "10", "NOS", "5900.00", "0%", "0.00", "59000.00")],
        totals=[
            "Subtotal: 59,000.00",
            "Total Tax: 0.00",
            "Grand Total: 59,000.00",
        ],
    )


def changed_bank_details() -> bytes:
    """Fixture 12: invoice bank account differs from the vendor master."""
    return invoice_pdf(
        invoice_number="INV-BANK-1",
        po_number="PO-50021",
        extra_lines=["Bank Account: 4444555566667777"],
    )


def credit_note() -> bytes:
    """Fixture 13: a credit note is not a standard invoice."""
    return invoice_pdf(
        invoice_number="CN-2026-1",
        po_number=None,
        title="Credit Note",
        table_rows=[("Office Chairs", "1", "NOS", "5000.00", "18%", "900.00", "5900.00")],
        totals=[
            "Subtotal: 5,000.00",
            "Total Tax: 900.00",
            "Grand Total: 5,900.00",
        ],
    )


def invalid_gstin() -> bytes:
    """Fixture 14: valid GSTIN shape with an invalid checksum."""
    return invoice_pdf(invoice_number="INV-GST-1", po_number="PO-50021", gstin="27AAAAA0000A1Z3")


def corrupt_or_encrypted_pdf() -> bytes:
    """Fixture 15: corrupt file; the intake stage must reject it."""
    return corrupt_pdf()


def concurrent_invoice_a() -> bytes:
    """Fixture 16a: the whole PO-100000 balance."""
    return split_po_invoice(100, 100000)


def concurrent_invoice_b() -> bytes:
    """Fixture 16b: a second invoice after the balance is exhausted."""
    return split_po_invoice(10, 10000)


FIXTURE_BUILDERS: dict[str, tuple[Callable[[], bytes], ...]] = {
    "clean_text_exact_po": (clean_text_exact_po,),
    "scanned_partly_unreadable": (scanned_partly_unreadable,),
    "split_po_100000": (
        lambda: split_po_invoice(60, 60000),
        lambda: split_po_invoice(40, 40000),
        lambda: split_po_invoice(10, 10000),
    ),
    "duplicate_rescan": (clean_text_exact_po, duplicate_rescan),
    "tax_inclusive_variance": (tax_inclusive_variance,),
    "missing_invoice_number": (missing_invoice_number,),
    "ambiguous_po": (ambiguous_po,),
    "amount_above_po": (amount_above_po,),
    "blocked_vendor": (blocked_vendor,),
    "cancelled_po": (cancelled_po,),
    "bundled_line_items": (bundled_line_items,),
    "changed_bank_details": (changed_bank_details,),
    "credit_note": (credit_note,),
    "invalid_gstin": (invalid_gstin,),
    "corrupt_or_encrypted_pdf": (corrupt_or_encrypted_pdf,),
    "concurrent_invoices": (concurrent_invoice_a, concurrent_invoice_b),
}

FIXTURE_DOCUMENT_NAMES: dict[str, tuple[str, ...]] = {
    "clean_text_exact_po": ("clean_text_exact_po.pdf",),
    "scanned_partly_unreadable": ("scanned_partly_unreadable.pdf",),
    "split_po_100000": (
        "split_po_100000_invoice_a.pdf",
        "split_po_100000_invoice_b.pdf",
        "split_po_100000_invoice_c.pdf",
    ),
    "duplicate_rescan": ("duplicate_rescan_original.pdf", "duplicate_rescan.pdf"),
    "tax_inclusive_variance": ("tax_inclusive_variance.pdf",),
    "missing_invoice_number": ("missing_invoice_number.pdf",),
    "ambiguous_po": ("ambiguous_po.pdf",),
    "amount_above_po": ("amount_above_po.pdf",),
    "blocked_vendor": ("blocked_vendor.pdf",),
    "cancelled_po": ("cancelled_po.pdf",),
    "bundled_line_items": ("bundled_line_items.pdf",),
    "changed_bank_details": ("changed_bank_details.pdf",),
    "credit_note": ("credit_note.pdf",),
    "invalid_gstin": ("invalid_gstin.pdf",),
    "corrupt_or_encrypted_pdf": ("corrupt_or_encrypted.pdf",),
    "concurrent_invoices": ("concurrent_invoice_a.pdf", "concurrent_invoice_b.pdf"),
}


# ---------------------------------------------------------------------------
# Extended labelled corpus (metric variations)
# ---------------------------------------------------------------------------


def approved_half_po() -> bytes:
    return invoice_pdf(
        invoice_number="INV-HALF-1",
        po_number="PO-50021",
        table_rows=[("Office Chairs", "5", "NOS", "5000.00", "18%", "4500.00", "29500.00")],
        totals=[
            "Subtotal: 25,000.00",
            "CGST @ 9% 2,250.00",
            "SGST @ 9% 2,250.00",
            "Total Tax: 4,500.00",
            "Grand Total: 29,500.00",
        ],
    )


def approved_zero_tax() -> bytes:
    return invoice_pdf(
        invoice_number="INV-26001",
        po_number="PO-100000",
        table_rows=[("Consulting services", "20", "HRS", "1000.00", "0%", "0.00", "20000.00")],
        totals=[
            "Subtotal: 20,000.00",
            "Total Tax: 0.00",
            "Grand Total: 20,000.00",
        ],
    )


def missing_po() -> bytes:
    return invoice_pdf(invoice_number="INV-NOPO-1", po_number=None)


def unknown_vendor() -> bytes:
    return invoice_pdf(
        invoice_number="INV-UNKNOWN-1",
        po_number="PO-50021",
        vendor="ABC Supply Pvt Ltd",
    )


def pending_vendor() -> bytes:
    return invoice_pdf(
        invoice_number="INV-PENDING-1",
        po_number="PO-70001",
        vendor="XYZ Traders",
        gstin="29BBBBB1111B2ZI",
        table_rows=[("Stationery bundle", "50", "NOS", "500.00", "0%", "0.00", "25000.00")],
        totals=[
            "Subtotal: 25,000.00",
            "Total Tax: 0.00",
            "Grand Total: 25,000.00",
        ],
    )


def currency_mismatch() -> bytes:
    return invoice_pdf(
        invoice_number="INV-USD-1",
        po_number="PO-50021",
        currency="USD",
    )


def closed_po() -> bytes:
    return invoice_pdf(
        invoice_number="INV-CLOSED-1",
        po_number="PO-CLOSED",
        table_rows=[("Monitor", "5", "NOS", "3000.00", "0%", "0.00", "15000.00")],
        totals=[
            "Subtotal: 15,000.00",
            "Total Tax: 0.00",
            "Grand Total: 15,000.00",
        ],
    )


def duplicate_number_reuse_original() -> bytes:
    return clean_text_exact_po()


def duplicate_number_reuse_second() -> bytes:
    return invoice_pdf(
        invoice_number="INV-1042",
        po_number="PO-50021",
        table_rows=[("Office Chairs", "5", "NOS", "5000.00", "18%", "4500.00", "29500.00")],
        totals=[
            "Subtotal: 25,000.00",
            "CGST @ 9% 2,250.00",
            "SGST @ 9% 2,250.00",
            "Total Tax: 4,500.00",
            "Grand Total: 29,500.00",
        ],
    )


def duplicate_likely_original() -> bytes:
    return clean_text_exact_po()


def duplicate_likely_second() -> bytes:
    return invoice_pdf(invoice_number="INV-1043", po_number="PO-50021")


def arithmetic_mismatch() -> bytes:
    return invoice_pdf(
        invoice_number="INV-ARITH-1",
        po_number="PO-50021",
        totals=[
            "Subtotal: 40,000.00",
            "CGST @ 9% 4,500.00",
            "SGST @ 9% 4,500.00",
            "Total Tax: 9,000.00",
            "Grand Total: 49,000.00",
        ],
    )


def taxid_mismatch() -> bytes:
    return invoice_pdf(
        invoice_number="INV-TAXID-1",
        po_number="PO-50021",
        gstin="29BBBBB1111B2ZI",
    )


def qty_exceeds_remaining() -> bytes:
    return invoice_pdf(
        invoice_number="INV-QTY-1",
        po_number="PO-50021",
        table_rows=[("Office Chairs", "15", "NOS", "5000.00", "18%", "13500.00", "88500.00")],
        totals=[
            "Subtotal: 75,000.00",
            "CGST @ 9% 6,750.00",
            "SGST @ 9% 6,750.00",
            "Total Tax: 13,500.00",
            "Grand Total: 88,500.00",
        ],
    )


def scanned_clean() -> bytes:
    return scanned_pdf_of(clean_text_exact_po(), dpi=200)


def degraded_scan() -> bytes:
    """A low-resolution scan of the clean invoice (OCR should be poor)."""
    return scanned_pdf_of(clean_text_exact_po(), dpi=55)


def duplicate_leading_zeros_original() -> bytes:
    return clean_text_exact_po()


def duplicate_leading_zeros_second() -> bytes:
    return invoice_pdf(invoice_number="INV-01042", po_number="PO-50021")


def small_variance() -> bytes:
    return invoice_pdf(
        invoice_number="INV-11801",
        po_number="PO-11800",
        table_rows=[("Laptop", "1", "NOS", "10000.00", "18%", "1800.00", "11800.00")],
        totals=[
            "Subtotal: 10,000.00",
            "CGST @ 9% 900.00",
            "SGST @ 9% 900.00",
            "Total Tax: 1,800.00",
            "Grand Total: 11,801.00",
        ],
    )


CORPUS_BUILDERS: dict[str, tuple[Callable[[], bytes], ...]] = {
    "approved_half_po": (approved_half_po,),
    "approved_zero_tax": (approved_zero_tax,),
    "missing_po": (missing_po,),
    "unknown_vendor": (unknown_vendor,),
    "pending_vendor": (pending_vendor,),
    "currency_mismatch": (currency_mismatch,),
    "closed_po": (closed_po,),
    "duplicate_number_reuse": (duplicate_number_reuse_original, duplicate_number_reuse_second),
    "duplicate_likely": (duplicate_likely_original, duplicate_likely_second),
    "arithmetic_mismatch": (arithmetic_mismatch,),
    "taxid_mismatch": (taxid_mismatch,),
    "qty_exceeds_remaining": (qty_exceeds_remaining,),
    "scanned_clean": (scanned_clean,),
    "degraded_scan": (degraded_scan,),
    "duplicate_leading_zeros": (
        duplicate_leading_zeros_original,
        duplicate_leading_zeros_second,
    ),
    "small_variance": (small_variance,),
}

CORPUS_DOCUMENT_NAMES: dict[str, tuple[str, ...]] = {
    "approved_half_po": ("approved_half_po.pdf",),
    "approved_zero_tax": ("approved_zero_tax.pdf",),
    "missing_po": ("missing_po.pdf",),
    "unknown_vendor": ("unknown_vendor.pdf",),
    "pending_vendor": ("pending_vendor.pdf",),
    "currency_mismatch": ("currency_mismatch.pdf",),
    "closed_po": ("closed_po.pdf",),
    "duplicate_number_reuse": (
        "duplicate_number_reuse_original.pdf",
        "duplicate_number_reuse_second.pdf",
    ),
    "duplicate_likely": ("duplicate_likely_original.pdf", "duplicate_likely_second.pdf"),
    "arithmetic_mismatch": ("arithmetic_mismatch.pdf",),
    "taxid_mismatch": ("taxid_mismatch.pdf",),
    "qty_exceeds_remaining": ("qty_exceeds_remaining.pdf",),
    "scanned_clean": ("scanned_clean.pdf",),
    "degraded_scan": ("degraded_scan.pdf",),
    "duplicate_leading_zeros": (
        "duplicate_leading_zeros_original.pdf",
        "duplicate_leading_zeros_second.pdf",
    ),
    "small_variance": ("small_variance.pdf",),
}


__all__ = [
    "CORPUS_BUILDERS",
    "CORPUS_DOCUMENT_NAMES",
    "FIXTURE_BUILDERS",
    "FIXTURE_DOCUMENT_NAMES",
    "GSTIN",
    "VENDOR",
    "ambiguous_po",
    "amount_above_po",
    "approved_half_po",
    "approved_zero_tax",
    "arithmetic_mismatch",
    "blocked_vendor",
    "bundled_line_items",
    "cancelled_po",
    "changed_bank_details",
    "clean_text_exact_po",
    "closed_po",
    "concurrent_invoice_a",
    "concurrent_invoice_b",
    "corrupt_or_encrypted_pdf",
    "credit_note",
    "currency_mismatch",
    "degraded_scan",
    "duplicate_leading_zeros_original",
    "duplicate_leading_zeros_second",
    "duplicate_likely_original",
    "duplicate_likely_second",
    "duplicate_number_reuse_original",
    "duplicate_number_reuse_second",
    "duplicate_rescan",
    "invalid_gstin",
    "invoice_pdf",
    "missing_invoice_number",
    "missing_po",
    "pending_vendor",
    "qty_exceeds_remaining",
    "scanned_clean",
    "scanned_partly_unreadable",
    "small_variance",
    "split_po_invoice",
    "tax_inclusive_variance",
    "taxid_mismatch",
    "unknown_vendor",
]
