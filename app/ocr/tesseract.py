"""Tesseract OCR implementation via ``pytesseract.image_to_data``."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import numpy as np
import pytesseract

from app.contracts.document import PageWord
from app.ocr.base import OcrEngine, TessdataNotFoundError, resolve_tessdata_dir
from app.ocr.preprocess import preprocess


class TesseractOcrEngine(OcrEngine):
    """Local Tesseract engine with configurable language data."""

    name = "tesseract"

    def __init__(
        self,
        *,
        tessdata_dir: str | Path | None = None,
        lang: str = "eng",
        page_segmentation_mode: int = 6,
    ) -> None:
        configured = (
            tessdata_dir if tessdata_dir is not None else os.environ.get("TESSDATA_PREFIX")
        )
        self._tessdata_dir = resolve_tessdata_dir(configured)
        self._lang = lang
        self._psm = page_segmentation_mode
        self._version: str | None = None

    @property
    def version(self) -> str:
        if self._version is None:
            self._version = str(pytesseract.get_tesseract_version())
        return self._version

    def _config(self) -> str:
        parts = [f"--psm {self._psm}"]
        if self._tessdata_dir is not None:
            parts.append(f'--tessdata-dir "{self._tessdata_dir}"')
        return " ".join(parts)

    def _ensure_language_data(self) -> None:
        if self._tessdata_dir is not None:
            return
        # A system-wide install may already carry the language file.
        try:
            pytesseract.get_languages(config="")
        except pytesseract.TesseractError as exc:
            raise TessdataNotFoundError(
                "Tesseract language data is missing. Run `python -m scripts.fetch_tessdata` "
                "or set TESSDATA_PREFIX."
            ) from exc
        if self._lang not in pytesseract.get_languages(config=""):
            raise TessdataNotFoundError(
                f"Tesseract language {self._lang!r} is unavailable. Run "
                "`python -m scripts.fetch_tessdata` or set TESSDATA_PREFIX."
            )

    def recognise(self, image: np.ndarray[Any, Any], page: int) -> list[PageWord]:
        """Return recognised words with confidence normalised to 0..1."""
        self._ensure_language_data()
        prepared = preprocess(image)
        data = pytesseract.image_to_data(
            prepared,
            lang=self._lang,
            config=self._config(),
            output_type=pytesseract.Output.DICT,
        )

        words: list[PageWord] = []
        for index, raw_text in enumerate(data["text"]):
            text = str(raw_text).strip()
            if not text:
                continue
            confidence_raw = float(data["conf"][index])
            if confidence_raw < 0:
                continue
            confidence = max(0.0, min(1.0, confidence_raw / 100.0))
            left = float(data["left"][index])
            top = float(data["top"][index])
            width = float(data["width"][index])
            height = float(data["height"][index])
            words.append(
                PageWord(
                    text=text,
                    confidence=confidence,
                    bbox=(left, top, left + width, top + height),
                    page=page,
                )
            )
        return words


__all__ = ["TesseractOcrEngine"]
