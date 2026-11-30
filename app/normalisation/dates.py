"""Date normalisation to ISO 8601.

Ambiguous numeric dates are interpreted day-first, which is the convention on
Indian invoices. Unparseable input returns ``None`` rather than a guess.
"""

from __future__ import annotations

import re
from datetime import date, datetime

_ORDINAL = re.compile(r"(?i)(\d+)(st|nd|rd|th)")
_SEPARATORS = re.compile(r"[/.\-]")

_MONTH_FORMATS = (
    "%d %b %Y",
    "%d %B %Y",
    "%d-%b-%Y",
    "%d-%B-%Y",
    "%d %b, %Y",
    "%d %B, %Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%b %d %Y",
    "%B %d %Y",
)


def _expand_two_digit_year(year: int) -> int:
    if year >= 100:
        return year
    return 2000 + year if year < 70 else 1900 + year


def _parse_numeric(text: str) -> date | None:
    parts = [part for part in _SEPARATORS.split(text) if part]
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        return None

    first, second, third = parts
    if len(first) == 4:
        year, month, day = int(first), int(second), int(third)
    else:
        day, month, year = int(first), int(second), _expand_two_digit_year(int(third))

    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_date(value: str | None) -> date | None:
    """Parse a date string into a :class:`datetime.date`, or ``None``."""
    if value is None:
        return None
    text = _ORDINAL.sub(r"\1", value.strip())
    if not text:
        return None

    numeric = _parse_numeric(text)
    if numeric is not None:
        return numeric

    for fmt in _MONTH_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def normalise_date(value: str | None) -> date | None:
    """Alias for :func:`parse_date` used by extraction callers."""
    return parse_date(value)


__all__ = ["normalise_date", "parse_date"]
