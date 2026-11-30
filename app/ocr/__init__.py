"""PDF document processing and OCR."""

from app.ocr.base import OcrEngine, OcrError, TessdataNotFoundError
from app.ocr.pdf import (
    EncryptedPdfError,
    InvalidPdfError,
    PdfError,
    PdfExtraction,
    classify_document,
    extract_pdf,
    render_page,
    validate_pdf,
)
from app.ocr.tesseract import TesseractOcrEngine

__all__ = [
    "EncryptedPdfError",
    "InvalidPdfError",
    "OcrEngine",
    "OcrError",
    "PdfError",
    "PdfExtraction",
    "TessdataNotFoundError",
    "TesseractOcrEngine",
    "classify_document",
    "extract_pdf",
    "render_page",
    "validate_pdf",
]
