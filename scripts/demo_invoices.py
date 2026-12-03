"""Mock invoices for the one-command showcase.

The fixtures under ``tests/support`` are deliberately plain so the metrics run
is deterministic. The showcase adds a few realistic layouts on top of them:
a two-page invoice and a letterhead invoice. The text is still generated, but
the labels, spacing and visual treatment differ enough to show that extraction
does not depend on one template.

Every document stays inside the reference data in ``fixtures/reference``: the
purchase orders and vendors named here are real rows from those CSVs.
"""

from __future__ import annotations

import pymupdf

from tests.support.fixtures import invoice_pdf
from tests.support.pdfs import PAGE_HEIGHT, PAGE_WIDTH

_BODY = 9.5
_SMALL = 8.0


def _line(
    page: pymupdf.Page,
    x: float,
    y: float,
    text: str,
    *,
    size: float = _BODY,
    font: str = "helv",
) -> None:
    page.insert_text((x, y), text, fontname=font, fontsize=size)


def _rule(page: pymupdf.Page, y: float, *, width: float = 1.0) -> None:
    page.draw_line(
        pymupdf.Point(40, y),
        pymupdf.Point(PAGE_WIDTH - 40, y),
        color=(0.55, 0.58, 0.62),
        width=width,
    )


def multipage_invoice() -> bytes:
    """A two-page invoice: header on page one, items and totals on page two."""
    document = pymupdf.open()

    first = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    _line(first, 40, 58, "ABC SUPPLIES PVT LTD", size=16, font="hebo")
    _line(first, 40, 76, "12 Industrial Estate, Pune 411001", size=_SMALL)
    _line(first, 400, 58, "TAX INVOICE", size=14, font="hebo")
    _line(first, 400, 78, "Original for recipient", size=_SMALL)
    _rule(first, 90)

    _line(first, 40, 116, "Invoice No: INV-MP-9001")
    _line(first, 40, 132, "Invoice Date: 16/11/2026")
    _line(first, 40, 148, "Due Date: 01/12/2026")
    _line(first, 40, 164, "PO Number: PO-AMBIG-A")
    _line(first, 40, 180, "Currency: INR")
    _line(first, 40, 196, "GSTIN: 27AAAAA0000A1Z2")
    _line(first, 40, 212, "Vendor: ABC Supplies Pvt Ltd")
    _line(first, 40, 228, "Payment Terms: Net 15")

    _line(first, 400, 262, "Bill To:", size=_SMALL)
    _line(first, 400, 278, "VeriPay Demo Company", size=_SMALL)
    _line(first, 400, 294, "Finance Department", size=_SMALL)
    _line(first, 400, 310, "Pune 411045", size=_SMALL)

    _line(first, 40, 350, "Page 1 of 2", size=_SMALL)
    _line(first, 40, 366, "Line items continue on page 2.", size=_SMALL)
    _rule(first, PAGE_HEIGHT - 60)

    second = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    _line(second, 40, 58, "ABC SUPPLIES PVT LTD", size=12, font="hebo")
    _line(second, 400, 58, "Invoice INV-MP-9001", size=_SMALL)
    _rule(second, 72)

    columns = (40, 220, 265, 320, 390, 460, 515)
    headers = ("Description", "Qty", "Unit", "Unit Price", "Tax Rate", "Tax Amount", "Line Total")
    for x, header in zip(columns, headers, strict=True):
        _line(second, x, 102, header, size=_SMALL, font="hebo")
    _rule(second, 108)

    row = ("Ergonomic Chair", "2", "NOS", "5000.00", "20%", "2000.00", "12000.00")
    for x, cell in zip(columns, row, strict=True):
        _line(second, x, 128, cell)
    _rule(second, 138)

    totals = (
        "Subtotal: 10,000.00",
        "CGST @ 10% 1,000.00",
        "SGST @ 10% 1,000.00",
        "Total Tax: 2,000.00",
        "Grand Total: 12,000.00",
    )
    y = 172
    for total in totals:
        _line(second, 360, y, total, size=_BODY)
        y += 17

    _line(second, 40, 300, "Amount in words: Twelve Thousand Rupees Only", size=_SMALL)
    _line(second, 40, PAGE_HEIGHT - 60, "Page 2 of 2", size=_SMALL)

    data: bytes = document.tobytes()
    document.close()
    return data


def letterhead_invoice() -> bytes:
    """A single-page invoice in a different letterhead and label style."""
    document = pymupdf.open()
    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)

    page.draw_rect(
        pymupdf.Rect(0, 0, PAGE_WIDTH, 96),
        color=None,
        fill=(0.10, 0.16, 0.28),
    )
    page.insert_text(
        (40, 44),
        "ABC SUPPLIES PVT LTD",
        fontname="hebo",
        fontsize=17,
        color=(1, 1, 1),
    )
    page.insert_text(
        (40, 64),
        "Industrial Estate, Pune 411001  |  GSTIN 27AAAAA0000A1Z2",
        fontname="helv",
        fontsize=_SMALL,
        color=(0.85, 0.88, 0.92),
    )
    page.insert_text(
        (PAGE_WIDTH - 175, 44),
        "TAX INVOICE",
        fontname="hebo",
        fontsize=13,
        color=(1, 1, 1),
    )

    _line(page, 380, 120, "Invoice No: INV-LEG-9002", size=9)
    _line(page, 380, 136, "Invoice Date: 17/11/2026", size=9)
    _line(page, 380, 152, "Purchase Order No: PO-AMBIG-B", size=9)
    _line(page, 40, 190, "Supplier: ABC Supplies Pvt Ltd", size=9)
    _line(page, 40, 206, "Currency: INR", size=9)
    _line(page, 40, 222, "Payment Terms: Net 30", size=9)

    _rule(page, 240, width=1.2)

    columns = (40, 150, 215, 275, 350, 425, 505)
    headers = ("Particulars", "Qty", "UOM", "Rate", "GST Rate", "Tax Amount", "Line Total")
    for x, header in zip(columns, headers, strict=True):
        _line(page, x, 262, header, size=_SMALL, font="hebo")
    _rule(page, 268)

    row = ("Ergonomic Chair", "2", "NOS", "5050.00", "20%", "2020.00", "12120.00")
    for x, cell in zip(columns, row, strict=True):
        _line(page, x, 290, cell, size=9)
    _rule(page, 300)

    totals = (
        ("Subtotal", "10,100.00"),
        ("CGST @ 10%", "1,010.00"),
        ("SGST @ 10%", "1,010.00"),
        ("Total GST", "2,020.00"),
        ("Invoice Total", "12,120.00"),
    )
    y = 336
    for label, value in totals:
        size = 11 if label == "Invoice Total" else 9
        font = "hebo" if label == "Invoice Total" else "helv"
        _line(page, 330, y, label, size=size, font=font)
        _line(page, 485, y, value, size=size, font=font)
        y += 19

    page.draw_rect(
        pymupdf.Rect(325, 310, PAGE_WIDTH - 40, y - 6),
        color=(0.10, 0.16, 0.28),
        width=1.2,
    )
    _line(
        page,
        40,
        450,
        "Amount in words: Twelve Thousand One Hundred Twenty Rupees Only",
        size=_SMALL,
    )

    data: bytes = document.tobytes()
    document.close()
    return data


def duplicate_invoice(invoice_number: str) -> bytes:
    """A clean invoice used twice to demonstrate duplicate detection."""
    return invoice_pdf(
        invoice_number=invoice_number,
        po_number="PO-11800",
        table_rows=[("Laptop", "1", "NOS", "10000.00", "18%", "1800.00", "11800.00")],
        totals=[
            "Subtotal: 10,000.00",
            "CGST @ 9% 900.00",
            "SGST @ 9% 900.00",
            "Total Tax: 1,800.00",
            "Grand Total: 11,800.00",
        ],
    )


__all__ = ["duplicate_invoice", "letterhead_invoice", "multipage_invoice"]
