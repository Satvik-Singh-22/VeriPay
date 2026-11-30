"""Detection of tax-inclusive versus tax-exclusive prices.

Only explicit wording sets a value. When the document is silent the result is
``None`` so callers can treat the basis as unknown instead of guessing.
"""

from __future__ import annotations

import re

_INCLUSIVE = re.compile(
    r"(?i)(?:"
    r"inclusive\s+of\s+(?:taxes|tax|gst)|"
    r"tax(?:es)?\s+inclusive|"
    r"inclusive\s+price|"
    r"incl\.?\s*(?:of\s*)?(?:taxes|tax|gst)|"
    r"including\s+(?:taxes|tax|gst)|"
    r"gst\s+included|"
    r"price\s+includes\s+(?:taxes|tax|gst)"
    r")"
)
_EXCLUSIVE = re.compile(
    r"(?i)(?:"
    r"exclusive\s+of\s+(?:taxes|tax|gst)|"
    r"tax(?:es)?\s+exclusive|"
    r"(?:taxes|gst)\s+extra|"
    r"plus\s+(?:taxes|tax|gst)|"
    r"excl\.?\s*(?:of\s*)?(?:taxes|tax|gst)|"
    r"before\s+(?:taxes|tax|gst)"
    r")"
)


def detect_tax_inclusive(text: str | None) -> bool | None:
    """Return ``True``/``False`` only when the text explicitly states the basis."""
    if text is None:
        return None
    if _INCLUSIVE.search(text):
        return True
    if _EXCLUSIVE.search(text):
        return False
    return None


__all__ = ["detect_tax_inclusive"]
