"""T1.4: OcrEngine interface and Tesseract implementation."""

from __future__ import annotations

import numpy as np
import pymupdf

from app.ocr.base import TessdataNotFoundError
from app.ocr.tesseract import TesseractOcrEngine
from tests.support.pdfs import degraded_scan, scanned_pdf


def _render_first_page(data: bytes, *, dpi: int = 200) -> np.ndarray:
    document = pymupdf.open("pdf", data)
    pixmap = document[0].get_pixmap(dpi=dpi, alpha=False)
    image = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(
        pixmap.height, pixmap.width, pixmap.n
    )
    if pixmap.n == 1:
        image = np.repeat(image, 3, axis=2)
    document.close()
    return image


def test_engine_method_records_tesseract_version() -> None:
    engine = TesseractOcrEngine(tessdata_dir="tessdata")
    assert engine.name == "tesseract"
    assert engine.method.startswith("ocr:tesseract:")
    assert engine.version
    assert engine.method == f"ocr:tesseract:{engine.version}"


def test_scanned_page_recognise_returns_words_with_confidence_and_bbox() -> None:
    engine = TesseractOcrEngine(tessdata_dir="tessdata")
    words = engine.recognise(_render_first_page(scanned_pdf()), 1)
    assert words
    for word in words:
        assert word.text.strip()
        assert 0.0 <= word.confidence <= 1.0
        assert len(word.bbox) == 4
        assert word.bbox[2] > word.bbox[0]
        assert word.bbox[3] > word.bbox[1]
        assert word.page == 1


def test_degraded_scan_yields_lower_mean_confidence_than_clean_scan() -> None:
    engine = TesseractOcrEngine(tessdata_dir="tessdata")

    clean_words = engine.recognise(_render_first_page(scanned_pdf(), dpi=200), 1)
    degraded_words = engine.recognise(_render_first_page(degraded_scan()), 1)

    clean_mean = sum(word.confidence for word in clean_words) / len(clean_words)
    degraded_mean = sum(word.confidence for word in degraded_words) / len(degraded_words)
    assert degraded_mean < clean_mean
    assert clean_mean > 0.0
    assert degraded_mean < clean_mean


def test_missing_tessdata_raises_tessdata_error() -> None:
    engine = TesseractOcrEngine(tessdata_dir="/tmp/opencode/definitely-missing-tessdata")
    if engine._tessdata_dir is not None:  # pragma: no cover - defensive
        raise AssertionError("tessdata resolution should not fall back")
    try:
        engine.recognise(_render_first_page(scanned_pdf()), 1)
    except TessdataNotFoundError:
        pass
    else:  # pragma: no cover - depends on host installation
        raise AssertionError("expected TessdataNotFoundError for a missing directory")
