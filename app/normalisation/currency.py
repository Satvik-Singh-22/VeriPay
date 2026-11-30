"""Currency symbol and code normalisation to ISO 4217."""

from __future__ import annotations

import re

_SYMBOL_MAP: dict[str, str] = {
    "₹": "INR",
    "RS": "INR",
    "RS.": "INR",
    "INR": "INR",
    "RUPEE": "INR",
    "RUPEES": "INR",
    "$": "USD",
    "US$": "USD",
    "USD": "USD",
    "€": "EUR",
    "EUR": "EUR",
    "£": "GBP",
    "GBP": "GBP",
    "¥": "JPY",
    "JPY": "JPY",
    "AED": "AED",
    "SGD": "SGD",
}

_KNOWN_CODES = {
    "AED",
    "AUD",
    "BDT",
    "CAD",
    "CHF",
    "CNY",
    "EUR",
    "GBP",
    "HKD",
    "IDR",
    "INR",
    "JPY",
    "KRW",
    "LKR",
    "MYR",
    "NPR",
    "NZD",
    "PHP",
    "PKR",
    "SAR",
    "SGD",
    "THB",
    "USD",
    "ZAR",
}
_CODE_RE = re.compile(r"\b([A-Z]{3})\b")
_SYMBOL_RE = re.compile(r"(₹|€|£|¥|\$|Rs\.?|US\$)", re.IGNORECASE)


def normalise_currency(value: str | None) -> str | None:
    """Return a three-letter ISO currency code, or ``None`` when unknown."""
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None

    symbol = _SYMBOL_RE.search(text)
    if symbol is not None:
        key = symbol.group(0).upper()
        if key in _SYMBOL_MAP:
            return _SYMBOL_MAP[key]

    for match in _CODE_RE.finditer(text.upper()):
        candidate = match.group(1)
        if candidate in _KNOWN_CODES:
            return candidate

    upper = text.upper()
    if upper in _SYMBOL_MAP:
        return _SYMBOL_MAP[upper]
    return None


__all__ = ["normalise_currency"]
