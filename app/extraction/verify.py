"""Source verification for extracted values (hard rule 5).

A value is accepted only when it can be found in the native text or OCR words
after normalisation. This is what stops a hallucinating LLM, or a parser bug,
from inventing a field that is not on the page.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.contracts.document import BBox, DocumentPage, PageLine, PageWord

_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
_DIGIT_RE = re.compile(r"\d+")
# A numeric token keeps grouping separators so ``1,00,000.00`` is compared as a
# whole; it intentionally does not swallow letters, so ``INV-1042`` is ``1042``.
_NUMBER_TOKEN_RE = re.compile(r"\d[\d,./-]*\d|\d")


@dataclass(frozen=True)
class VerificationResult:
    verified: bool
    page: int | None = None
    bbox: BBox | None = None


def _tokens(text: str) -> list[str]:
    return [token.lower() for token in _TOKEN_RE.findall(text)]


def _word_tokens(words: tuple[PageWord, ...] | list[PageWord]) -> list[str]:
    tokens: list[str] = []
    for word in words:
        tokens.extend(_tokens(word.text))
    return tokens


def _bbox_for(line: PageLine, raw: str) -> BBox:
    if not any(character.isalpha() for character in raw):
        digits = _DIGIT_RE.sub("", raw)
        numeric = [
            word
            for word in line.words
            if re.sub(r"\D", "", word.text) == digits and digits
        ]
        if numeric:
            return (
                min(word.bbox[0] for word in numeric),
                min(word.bbox[1] for word in numeric),
                max(word.bbox[2] for word in numeric),
                max(word.bbox[3] for word in numeric),
            )
        return line.bbox

    raw_tokens = set(_tokens(raw))
    if raw_tokens:
        matched = [word for word in line.words if raw_tokens & set(_tokens(word.text))]
        if matched:
            return (
                min(word.bbox[0] for word in matched),
                min(word.bbox[1] for word in matched),
                max(word.bbox[2] for word in matched),
                max(word.bbox[3] for word in matched),
            )
    return line.bbox


def _digits_of_number(token: str) -> str:
    return re.sub(r"\D", "", token)


def _line_matches(
    line: PageLine,
    raw: str,
    raw_tokens: list[str],
    digits: str,
    has_alpha: bool,
) -> bool:
    lowered = raw.lower()
    line_text = line.text.lower()

    if has_alpha:
        if lowered in line_text:
            return True
        line_tokens = set(_word_tokens(line.words)) or set(_tokens(line.text))
        return bool(raw_tokens) and all(token in line_tokens for token in raw_tokens)

    # Numeric values must match a complete numeric token. A bare ``10`` must not
    # be "verified" by the ``10`` inside ``INV-1042``.
    if not digits:
        return False
    for token in _NUMBER_TOKEN_RE.findall(line.text):
        if _digits_of_number(token) == digits:
            return True
    return False


def verify_value(raw: str, pages: list[DocumentPage]) -> VerificationResult:
    """Search the source pages for *raw*, returning where it was found."""
    needle = raw.strip()
    if not needle:
        return VerificationResult(verified=False)

    raw_tokens = _tokens(needle)
    digits = "".join(_DIGIT_RE.findall(needle))
    has_alpha = any(character.isalpha() for character in needle)

    for page in pages:
        for line in page.lines:
            if _line_matches(line, needle, raw_tokens, digits, has_alpha):
                return VerificationResult(
                    verified=True,
                    page=page.page_number,
                    bbox=_bbox_for(line, needle),
                )

    return VerificationResult(verified=False)


__all__ = ["VerificationResult", "verify_value"]
