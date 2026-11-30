"""Unit-of-measure normalisation."""

from __future__ import annotations

import re

_UNIT_MAP: dict[str, str] = {
    "NO": "NOS",
    "NOS": "NOS",
    "NOS.": "NOS",
    "NUMBER": "NOS",
    "NUM": "NOS",
    "PC": "PCS",
    "PCS": "PCS",
    "PIECE": "PCS",
    "PIECES": "PCS",
    "EA": "EA",
    "EACH": "EA",
    "HR": "HRS",
    "HRS": "HRS",
    "HOUR": "HRS",
    "HOURS": "HRS",
    "KG": "KGS",
    "KGS": "KGS",
    "KILOGRAM": "KGS",
    "KILOGRAMS": "KGS",
    "G": "G",
    "GM": "G",
    "GRAM": "G",
    "GRAMS": "G",
    "M": "MTR",
    "MTR": "MTR",
    "METER": "MTR",
    "METERS": "MTR",
    "METRE": "MTR",
    "METRES": "MTR",
    "L": "LTR",
    "LTR": "LTR",
    "LITRE": "LTR",
    "LITRES": "LTR",
    "LITER": "LTR",
    "LITERS": "LTR",
    "BOX": "BOX",
    "CTN": "CTN",
    "CARTON": "CTN",
    "SET": "SET",
    "UNIT": "UNIT",
    "UNITS": "UNIT",
    "PACK": "PACK",
    "PKT": "PKT",
    "BAG": "BAG",
}

_PUNCTUATION = re.compile(r"[^A-Z0-9 ]+")


def normalise_unit(value: str | None) -> str | None:
    """Return a canonical uppercase unit, or ``None`` when absent/unknown."""
    if value is None:
        return None
    text = value.strip().upper()
    if not text:
        return None
    text = _PUNCTUATION.sub("", text)
    text = " ".join(text.split())
    if not text:
        return None
    if text in _UNIT_MAP:
        return _UNIT_MAP[text]
    return text


__all__ = ["normalise_unit"]
