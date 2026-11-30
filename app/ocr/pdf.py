"""PDF validation, per-page classification and native/OCR text extraction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pymupdf

from app.contracts.document import (
    DocumentPage,
    PageType,
    PageWord,
    PdfType,
    group_words_into_lines,
)
from app.ocr.base import OcrEngine
from app.policy.schema import DocumentProcessingPolicy


class PdfError(ValueError):
    """Base class for unreadable PDF inputs."""


class InvalidPdfError(PdfError):
    """The upload is not a readable PDF."""


class EncryptedPdfError(PdfError):
    """The upload is password protected."""


@dataclass(frozen=True)
class PdfExtraction:
    """Result of processing one PDF."""

    pages: list[DocumentPage]
    pdf_type: PdfType


def _looks_like_pdf(data: bytes) -> bool:
    if data.lstrip().startswith(b"%PDF-"):
        return True
    try:
        import magic

        mime = magic.from_buffer(data[:2048], mime=True)
    except Exception:  # pragma: no cover - libmagic unavailable
        return False
    return mime in {"application/pdf", "application/x-pdf"}


def validate_pdf(data: bytes) -> None:
    """Raise a specific error when *data* is not a readable, unencrypted PDF."""
    if not data:
        raise InvalidPdfError("empty file")
    if not _looks_like_pdf(data):
        raise InvalidPdfError("file is not a PDF")

    try:
        document: Any = pymupdf.open(  # type: ignore[no-untyped-call]
            stream=data, filetype="pdf"
        )
    except Exception as exc:  # pymupdf raises a variety of low-level errors
        raise InvalidPdfError("PDF could not be opened") from exc

    try:
        if document.needs_pass:
            raise EncryptedPdfError("PDF is password protected")
        if not document.is_pdf:
            raise InvalidPdfError("file is not a PDF")
        if document.page_count < 1:
            raise InvalidPdfError("PDF has no pages")
        for index in range(document.page_count):
            page = document.load_page(index)
            page.get_text("words")  # force a parse to surface corruption
    except (InvalidPdfError, EncryptedPdfError):
        raise
    except Exception as exc:
        raise InvalidPdfError("PDF is corrupt or unreadable") from exc
    finally:
        document.close()


def _native_words(page: Any, page_number: int) -> list[PageWord]:
    words: list[PageWord] = []
    for raw in page.get_text("words"):
        if len(raw) < 5:
            continue
        text = str(raw[4]).strip()
        if not text:
            continue
        bbox = (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))
        words.append(PageWord(text=text, confidence=1.0, bbox=bbox, page=page_number))
    return words


def _classify_page(
    native_text: str,
    native_words: list[PageWord],
    policy: DocumentProcessingPolicy,
) -> PageType:
    characters = len(native_text.strip())
    if (
        characters >= policy.min_native_chars_per_page
        and len(native_words) >= policy.min_native_words_per_page
    ):
        return "text"
    return "scanned"


def render_page(page: Any, dpi: int) -> np.ndarray[Any, Any]:
    """Render a page to an RGB numpy array at *dpi*."""
    pixmap = page.get_pixmap(dpi=dpi, alpha=False)
    image = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(
        pixmap.height, pixmap.width, pixmap.n
    )
    if pixmap.n == 1:
        image = np.repeat(image, 3, axis=2)
    elif pixmap.n == 4:
        image = image[:, :, :3]
    return image


def classify_document(pages: list[DocumentPage]) -> PdfType:
    """Classify the whole document from its per-page types."""
    if not pages:
        return "scanned"
    types = {page.page_type for page in pages}
    if types == {"text"}:
        return "text"
    if types == {"scanned"}:
        return "scanned"
    return "mixed"


def extract_pdf(
    data: bytes,
    policy: DocumentProcessingPolicy,
    *,
    ocr_engine: OcrEngine | None = None,
) -> PdfExtraction:
    """Extract per-page text and geometry, invoking OCR only on scanned pages."""
    validate_pdf(data)
    document: Any = pymupdf.open(  # type: ignore[no-untyped-call]
        stream=data, filetype="pdf"
    )
    pages: list[DocumentPage] = []
    try:
        for index in range(document.page_count):
            page = document.load_page(index)
            page_number = index + 1
            native_text = page.get_text("text")
            native_words = _native_words(page, page_number)
            page_type = _classify_page(native_text, native_words, policy)

            if page_type == "text":
                lines = group_words_into_lines(native_words)
                pages.append(
                    DocumentPage(
                        page_number=page_number,
                        page_type="text",
                        text=native_text,
                        width=float(page.rect.width),
                        height=float(page.rect.height),
                        method="parser",
                        words=tuple(native_words),
                        lines=lines,
                    )
                )
                continue

            ocr_words: list[PageWord] = []
            if ocr_engine is not None:
                image = render_page(page, policy.render_dpi)
                ocr_words = ocr_engine.recognise(image, page_number)
            lines = group_words_into_lines(ocr_words)
            text = "\n".join(line.text for line in lines)
            pages.append(
                DocumentPage(
                    page_number=page_number,
                    page_type="scanned",
                    text=text,
                    width=float(page.rect.width),
                    height=float(page.rect.height),
                    method=ocr_engine.method if ocr_engine is not None else "ocr",
                    words=tuple(ocr_words),
                    lines=lines,
                )
            )
    finally:
        document.close()

    return PdfExtraction(pages=pages, pdf_type=classify_document(pages))


__all__ = [
    "EncryptedPdfError",
    "InvalidPdfError",
    "PdfError",
    "PdfExtraction",
    "classify_document",
    "extract_pdf",
    "render_page",
    "validate_pdf",
]
