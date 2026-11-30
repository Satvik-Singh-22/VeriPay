"""OCR engine interface.

Engines return words with text, a calibrated 0..1 confidence and a bounding
box. Keeping this behind an interface lets PaddleOCR be added later without
touching the pipeline (Spec s6.4).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import numpy as np

from app.contracts.document import PageWord


class OcrError(RuntimeError):
    """Base class for OCR failures."""


class TessdataNotFoundError(OcrError):
    """Raised when Tesseract language data is not available."""


class OcrEngine(ABC):
    """Abstract OCR engine."""

    name: str = "base"

    @property
    def version(self) -> str:
        """Engine version recorded in evidence; replace in concrete engines."""
        return "unknown"

    @property
    def method(self) -> str:
        """Stable evidence label recording engine name and version."""
        return f"ocr:{self.name}:{self.version}"

    @abstractmethod
    def recognise(self, image: np.ndarray[Any, Any], page: int) -> list[PageWord]:
        """Return recognised words for one rendered page image."""
        raise NotImplementedError


def resolve_tessdata_dir(configured: str | Path | None) -> Path | None:
    """Return the tessdata directory when it contains English data."""
    if configured is None:
        return None
    path = Path(configured)
    if (path / "eng.traineddata").exists():
        return path
    return None


__all__ = [
    "OcrEngine",
    "OcrError",
    "TessdataNotFoundError",
    "resolve_tessdata_dir",
]
