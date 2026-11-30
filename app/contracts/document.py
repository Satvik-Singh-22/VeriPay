"""Neutral document-processing types shared by OCR and extraction.

Like :mod:`app.contracts.invoice`, this module must not import any application
layer. Both ``app.ocr`` and ``app.extraction`` depend on it so they can share
page text and word geometry without importing each other.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

PageType = Literal["text", "scanned"]
PdfType = Literal["text", "scanned", "mixed"]
ExtractionMethod = Literal["native", "ocr"]

BBox = tuple[float, float, float, float]


@dataclass(frozen=True)
class PageWord:
    """A single word with its confidence and bounding box on a page."""

    text: str
    confidence: float
    bbox: BBox
    page: int


@dataclass(frozen=True)
class PageLine:
    """Words grouped into one visual line, ordered left to right."""

    text: str
    bbox: BBox
    page: int
    confidence: float
    words: tuple[PageWord, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class DocumentPage:
    """Extracted text and geometry for one PDF page."""

    page_number: int
    page_type: PageType
    text: str
    width: float
    height: float
    # "parser" for native text, or an engine label such as "ocr:tesseract:5.5.5".
    method: str
    words: tuple[PageWord, ...] = field(default_factory=tuple)
    lines: tuple[PageLine, ...] = field(default_factory=tuple)


def words_to_json(words: tuple[PageWord, ...] | list[PageWord]) -> list[dict[str, object]]:
    """Serialise words for storage in a JSON column."""
    return [
        {
            "text": word.text,
            "confidence": word.confidence,
            "bbox": list(word.bbox),
            "page": word.page,
        }
        for word in words
    ]


def words_from_json(payload: list[dict[str, object]], page: int) -> tuple[PageWord, ...]:
    """Rebuild words from a stored JSON payload."""
    words: list[PageWord] = []
    for item in payload:
        bbox_raw = item.get("bbox", [0.0, 0.0, 0.0, 0.0])
        if not isinstance(bbox_raw, list) or len(bbox_raw) != 4:
            continue
        bbox: BBox = (
            float(bbox_raw[0]),
            float(bbox_raw[1]),
            float(bbox_raw[2]),
            float(bbox_raw[3]),
        )
        words.append(
            PageWord(
                text=str(item.get("text", "")),
                confidence=float(str(item.get("confidence", 0.0))),
                bbox=bbox,
                page=int(str(item.get("page", page))),
            )
        )
    return tuple(words)


def group_words_into_lines(words: tuple[PageWord, ...] | list[PageWord]) -> tuple[PageLine, ...]:
    """Group words by vertical overlap into lines, ordered top-to-bottom.

    Words are bucketed by the vertical centre of their bounding box. The bucket
    height adapts to the median word height so slightly misaligned OCR words
    still land on the same line.
    """
    if not words:
        return ()

    ordered = sorted(words, key=lambda word: (word.bbox[1], word.bbox[0]))
    heights = sorted(max(word.bbox[3] - word.bbox[1], 1.0) for word in ordered)
    median_height = heights[len(heights) // 2]
    tolerance = max(median_height * 0.6, 2.0)

    rows: list[list[PageWord]] = []
    row_centres: list[float] = []
    for word in ordered:
        centre = (word.bbox[1] + word.bbox[3]) / 2.0
        if row_centres and abs(centre - row_centres[-1]) <= tolerance:
            rows[-1].append(word)
            count = len(rows[-1])
            row_centres[-1] = (row_centres[-1] * (count - 1) + centre) / count
        else:
            rows.append([word])
            row_centres.append(centre)

    lines: list[PageLine] = []
    for row in rows:
        row.sort(key=lambda word: word.bbox[0])
        text = " ".join(word.text for word in row if word.text)
        if not text:
            continue
        x0 = min(word.bbox[0] for word in row)
        y0 = min(word.bbox[1] for word in row)
        x1 = max(word.bbox[2] for word in row)
        y1 = max(word.bbox[3] for word in row)
        confidence = min(word.confidence for word in row)
        lines.append(
            PageLine(
                text=text,
                bbox=(x0, y0, x1, y1),
                page=row[0].page,
                confidence=confidence,
                words=tuple(row),
            )
        )
    lines.sort(key=lambda line: (line.bbox[1], line.bbox[0]))
    return tuple(lines)


__all__ = [
    "BBox",
    "DocumentPage",
    "ExtractionMethod",
    "PageLine",
    "PageType",
    "PageWord",
    "PdfType",
    "group_words_into_lines",
    "words_from_json",
    "words_to_json",
]
