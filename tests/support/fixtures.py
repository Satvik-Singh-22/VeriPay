"""Generated PDFs for the Spec s11 edge-case fixtures.

The documents are built at test time so no binary fixtures are committed. The
reference data they rely on lives in ``fixtures/reference``.
"""

from __future__ import annotations

from tests.support.pdfs import scanned_pdf_of, text_pdf

VENDOR = "ABC Supplies Pvt Ltd"
GSTIN = "27AAAAA0000A1Z2"


def _header(
    invoice_number: str | None,
    *,
    invoice_date: str = "15/11/2026",
    po_number: str | None = None,
    vendor: str = VENDOR,
) -> list[str]:
    lines = [vendor, "Tax Invoice"]
    if invoice_number is not None:
        lines.append(f"Invoice No: {invoice_number}")
    lines.append(f"Invoice Date: {invoice_date}")
    if po_number is not None:
        lines.append(f"PO Number: {po_number}")
    lines.extend([f"Vendor: {vendor}", "Currency: INR", f"GSTIN: {GSTIN}"])
    return lines


def clean_text_exact_po() -> bytes:
    """Fixture 1: clean text invoice matched exactly to PO-50021."""
    return text_pdf(
        _header("INV-1042", po_number="PO-50021"),
        table_rows=[("Office Chairs", "10", "NOS", "5000.00", "18%", "9000.00", "59000.00")],
        totals=[
            "Subtotal: 50,000.00",
            "CGST @ 9% 4,500.00",
            "SGST @ 9% 4,500.00",
            "Total Tax: 9,000.00",
            "Grand Total: 59,000.00",
        ],
    )


def scanned_partly_unreadable() -> bytes:
    """Fixture 2 (edge case 1): degraded scan with no PO and no readable total.

    The invoice number is deliberately distorted and the total line is omitted,
    so the total must stay null rather than being invented. A low render DPI
    exercises the OCR confidence path.
    """
    source = text_pdf(
        _header("lNV-1O42", po_number=None, vendor="ABC Supplies Pvt Ltd"),
        table_rows=[("Office Chairs", "10", "NOS", "5000.00", "18%", "9000.00", "59000.00")],
        totals=["Subtotal: 50,000.00", "CGST @ 9% 4,500.00", "SGST @ 9% 4,500.00"],
    )
    return scanned_pdf_of(source, dpi=90)


def split_po_invoice(quantity: int, amount: int) -> bytes:
    """Fixture 3 (edge case 2): one slice of PO-100000."""
    return text_pdf(
        _header(f"INV-SPLIT-{quantity}", po_number="PO-100000"),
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
    return text_pdf(
        _header("INV 1042", po_number="PO-50021"),
        table_rows=[("Office Chairs", "10", "NOS", "5000.00", "18%", "9000.00", "59000.00")],
        totals=[
            "Subtotal: 50,000.00",
            "CGST @ 9% 4,500.00",
            "SGST @ 9% 4,500.00",
            "Total Tax: 9,000.00",
            "Grand Total: 59,000.00",
        ],
    )


def tax_inclusive_variance() -> bytes:
    """Fixture 5 (edge case 4): 11,802 against an expected 11,800."""
    return text_pdf(
        _header("INV-11800", po_number="PO-11800"),
        table_rows=[("Laptop", "1", "NOS", "10000.00", "18%", "1800.00", "11800.00")],
        totals=[
            "Subtotal: 10,000.00",
            "CGST @ 9% 900.00",
            "SGST @ 9% 900.00",
            "Total Tax: 1,800.00",
            "Grand Total: 11,802.00",
        ],
    )


__all__ = [
    "clean_text_exact_po",
    "duplicate_rescan",
    "scanned_partly_unreadable",
    "split_po_invoice",
    "tax_inclusive_variance",
]
