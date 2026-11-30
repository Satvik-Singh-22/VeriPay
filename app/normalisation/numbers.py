"""Numeric normalisation, including Indian digit grouping.

``parse_decimal`` never invents a value: empty, unparseable and placeholder
strings return ``None``. A stated zero returns ``Decimal("0")``.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

_CURRENCY_TOKENS = re.compile(
    r"(?i)(?:₹|rs\.?|inr|\$|usd|€|eur|£|gbp|¥|jpy|aed|sgd)\s*"
)
_PLACEHOLDERS = {"", "-", "--", "n/a", "na", "nil", "none", "null", "not applicable"}
_TRAILING_MARKERS = re.compile(r"(?i)\s*(?:cr|dr|/-)\s*$")
_NUMBER_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")


def _clean(value: str) -> str:
    text = value.strip()
    text = _CURRENCY_TOKENS.sub("", text)
    text = text.replace("\u00a0", " ").replace(" ", "")
    text = _TRAILING_MARKERS.sub("", text)
    return text.strip()


def parse_decimal(value: str | None) -> Decimal | None:
    """Parse a monetary or numeric string into an exact ``Decimal``.

    Supports Indian grouping (``1,00,000``), western grouping (``100,000``),
    currency prefixes, a trailing minus and accounting parentheses.
    """
    if value is None:
        return None
    raw = value.strip()
    if raw.lower() in _PLACEHOLDERS:
        return None

    negative = False
    if raw.startswith("(") and raw.endswith(")"):
        negative = True
        raw = raw[1:-1]

    cleaned = _clean(raw)
    if cleaned.endswith("-"):
        negative = True
        cleaned = cleaned[:-1]
    cleaned = cleaned.replace(",", "")
    if not cleaned:
        return None
    if cleaned.lower() in _PLACEHOLDERS:
        return None
    if not _NUMBER_RE.fullmatch(cleaned):
        return None

    try:
        parsed = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not parsed.is_finite():
        return None
    return -parsed if negative else parsed


def parse_int(value: str | None) -> int | None:
    """Parse an integer, returning ``None`` when the value is not a whole number."""
    parsed = parse_decimal(value)
    if parsed is None or parsed != parsed.to_integral_value():
        return None
    return int(parsed)


def parse_percentage(value: str | None) -> Decimal | None:
    """Parse a percentage such as ``18%`` or ``18.0 %`` into ``Decimal("18")``."""
    if value is None:
        return None
    cleaned = value.strip().rstrip("%").strip()
    return parse_decimal(cleaned)


__all__ = ["parse_decimal", "parse_int", "parse_percentage"]
