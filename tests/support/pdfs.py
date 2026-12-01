"""Test helpers: generate small PDFs without shipping binary fixtures."""

from __future__ import annotations

import io
from collections.abc import Iterable

import pymupdf

PAGE_WIDTH = 595
PAGE_HEIGHT = 842

TABLE_COLUMNS = (40, 200, 250, 300, 370, 440, 500)
TABLE_HEADERS = (
    "Description",
    "Qty",
    "Unit",
    "Unit Price",
    "Tax Rate",
    "Tax Amount",
    "Line Total",
)

STANDARD_INVOICE_LINES: tuple[str, ...] = (
    "ACME SUPPLIES PVT LTD",
    "Tax Invoice",
    "Invoice No: INV-1042",
    "Invoice Date: 15/11/2026",
    "Due Date: 30/11/2026",
    "PO Number: PO-1001",
    "Currency: INR",
    "GSTIN: 27AAAAA0000A1Z2",
    "Vendor: ACME SUPPLIES PVT LTD",
    "Payment Terms: Net 30",
)


def _insert_line(page: pymupdf.Page, x: float, y: float, text: str, size: float) -> None:
    page.insert_text((x, y), text, fontname="helv", fontsize=size)


DEFAULT_TABLE_ROWS: tuple[tuple[str, ...], ...] = (
    ("Widget", "10", "NOS", "100.00", "18%", "180.00", "1180.00"),
)

DEFAULT_TOTALS: tuple[str, ...] = (
    "Subtotal: 1,000.00",
    "CGST @ 9% 90.00",
    "SGST @ 9% 90.00",
    "Total Tax: 180.00",
    "Grand Total: 1,180.00",
)


def text_pdf(
    lines: Iterable[str] = STANDARD_INVOICE_LINES,
    *,
    with_table: bool = True,
    table_rows: Iterable[tuple[str, ...]] = DEFAULT_TABLE_ROWS,
    totals: Iterable[str] = DEFAULT_TOTALS,
) -> bytes:
    """Build a native-text invoice PDF with a simple aligned line-item table."""
    document = pymupdf.open()
    page = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    y = 60.0
    for line in lines:
        _insert_line(page, 40.0, y, line, 10.0)
        y += 16.0

    if with_table:
        y += 8.0
        for x, header in zip(TABLE_COLUMNS, TABLE_HEADERS):
            _insert_line(page, x, y, header, 9.0)
        y += 16.0
        for cells in table_rows:
            for x, cell in zip(TABLE_COLUMNS, cells):
                _insert_line(page, x, y, cell, 9.0)
            y += 16.0
        y += 4.0
        for line in totals:
            _insert_line(page, 380.0, y, line, 10.0)
            y += 16.0

    data: bytes = document.tobytes()
    document.close()
    return data


def page_image_pdf(source: bytes, *, dpi: int = 200) -> bytes:
    """Render every page of *source* to an image-only PDF (a scan)."""
    original = pymupdf.open("pdf", source)
    scanned = pymupdf.open()
    for page in original:
        pixmap = page.get_pixmap(dpi=dpi, alpha=False)
        new_page = scanned.new_page(width=page.rect.width, height=page.rect.height)
        new_page.insert_image(new_page.rect, pixmap=pixmap)
    # Raster images compress far better with deflate enabled.
    buffer = io.BytesIO()
    scanned.save(buffer, garbage=3, deflate=True)
    data = buffer.getvalue()
    scanned.close()
    original.close()
    return data


def scanned_pdf(*, dpi: int = 200) -> bytes:
    """A single-page image-only scan of the standard invoice."""
    return page_image_pdf(text_pdf(), dpi=dpi)


def scanned_pdf_of(source: bytes, *, dpi: int = 200) -> bytes:
    """Rasterise an existing PDF into an image-only scan."""
    return page_image_pdf(source, dpi=dpi)


def degraded_scan() -> bytes:
    """A deliberately low-resolution scan used to test confidence calibration."""
    return scanned_pdf(dpi=60)


def mixed_pdf() -> bytes:
    """One native-text page followed by one image-only page."""
    document = pymupdf.open()
    first = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    _insert_line(first, 40.0, 60.0, "ACME SUPPLIES PVT LTD", 12.0)
    _insert_line(first, 40.0, 80.0, "Tax Invoice page one", 11.0)

    scanned_source = pymupdf.open("pdf", scanned_pdf())
    image_page = scanned_source[0]
    pixmap = image_page.get_pixmap(dpi=200, alpha=False)
    second = document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    second.insert_image(second.rect, pixmap=pixmap)
    scanned_source.close()

    data: bytes = document.tobytes()
    document.close()
    return data


def encrypted_pdf(password: str = "secret") -> bytes:
    """A password-protected PDF."""
    document = pymupdf.open("pdf", text_pdf())
    buffer = io.BytesIO()
    document.save(
        buffer,
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw=password,
        owner_pw=password,
    )
    document.close()
    return buffer.getvalue()


def corrupt_pdf() -> bytes:
    """Bytes that claim to be a PDF but cannot be parsed."""
    return b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n%%EOF"


__all__ = [
    "STANDARD_INVOICE_LINES",
    "corrupt_pdf",
    "degraded_scan",
    "encrypted_pdf",
    "mixed_pdf",
    "page_image_pdf",
    "scanned_pdf",
    "text_pdf",
]
