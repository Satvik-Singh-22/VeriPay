"""T1.3: PDF type detection and native text extraction."""

from __future__ import annotations

import pymupdf
import pytest

from app.ocr.pdf import (
    EncryptedPdfError,
    InvalidPdfError,
    classify_document,
    extract_pdf,
    validate_pdf,
)
from app.policy.loader import get_active_policy
from tests.support.pdfs import (
    mixed_pdf,
    scanned_pdf,
    text_pdf,
)


def _text_pdf_with_pages(lines_per_page: list[list[str]]) -> bytes:
    document = pymupdf.open()
    for lines in lines_per_page:
        page = document.new_page(width=595, height=842)
        y = 60.0
        for line in lines:
            page.insert_text((40.0, y), line, fontname="helv", fontsize=10.0)
            y += 16.0
    data: bytes = document.tobytes()
    document.close()
    return data


def test_text_pdf_is_classified_as_text() -> None:
    result = extract_pdf(text_pdf(), get_active_policy().document_processing)
    assert result.pdf_type == "text"
    assert result.pages[0].page_type == "text"
    assert result.pages[0].method == "parser"
    assert "INV-1042" in result.pages[0].text


def test_scanned_pdf_is_classified_as_scanned() -> None:
    result = extract_pdf(scanned_pdf(), get_active_policy().document_processing)
    assert result.pdf_type == "scanned"
    assert result.pages[0].page_type == "scanned"
    assert result.pages[0].method == "ocr"


def test_mixed_pdf_is_classified_as_mixed() -> None:
    result = extract_pdf(mixed_pdf(), get_active_policy().document_processing, ocr_engine=None)
    assert result.pdf_type == "mixed"
    assert [page.page_type for page in result.pages] == ["text", "scanned"]


def test_multi_page_text_preserves_page_numbers() -> None:
    data = _text_pdf_with_pages(
        [
            ["ACME SUPPLIES PVT LTD", "Tax Invoice", "Invoice No: INV-1042"],
            ["ACME SUPPLIES PVT LTD", "Tax Invoice", "Invoice No: INV-1043"],
        ]
    )
    result = extract_pdf(data, get_active_policy().document_processing)
    assert result.pdf_type == "text"
    assert [page.page_number for page in result.pages] == [1, 2]
    assert [page.text.strip() for page in result.pages] == [
        "ACME SUPPLIES PVT LTD\nTax Invoice\nInvoice No: INV-1042",
        "ACME SUPPLIES PVT LTD\nTax Invoice\nInvoice No: INV-1043",
    ]


def test_classify_document_only_over_all_scanned_pages() -> None:
    assert classify_document([]) == "scanned"


def test_valid_pdf_passes_validation() -> None:
    validate_pdf(text_pdf())


def test_empty_pdf_raises_invalid() -> None:
    import pytest


    with pytest.raises(InvalidPdfError):
        validate_pdf(b"")


def test_non_pdf_raises_invalid() -> None:

    with pytest.raises(InvalidPdfError):
        validate_pdf(b"hello world")


def test_corrupt_pdf_raises_invalid() -> None:

    with pytest.raises(InvalidPdfError):
        validate_pdf(b"%PDF-1.4\nbroken garbage")


def test_encrypted_pdf_raises_encrypted() -> None:

    from tests.support.pdfs import encrypted_pdf

    with pytest.raises(EncryptedPdfError):
        validate_pdf(encrypted_pdf())
