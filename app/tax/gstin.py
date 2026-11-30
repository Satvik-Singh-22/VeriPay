"""GSTIN format and mod-36 checksum validation (India GST)."""

from __future__ import annotations

import re

GSTIN_PATTERN = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
CHECKSUM_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_CHAR_VALUES = {character: index for index, character in enumerate(CHECKSUM_ALPHABET)}


def validate_gstin_format(value: str | None) -> bool:
    """Return whether *value* matches the 15-character GSTIN format."""
    if value is None:
        return False
    return GSTIN_PATTERN.fullmatch(value.strip().upper()) is not None


def gstin_checksum(first_fourteen: str) -> str:
    """Compute the GSTIN check character for the first 14 characters."""
    if len(first_fourteen) != 14:
        raise ValueError("expected exactly 14 GSTIN characters")
    total = 0
    factor = 1
    for character in first_fourteen.upper():
        value = _CHAR_VALUES[character]
        product = value * factor
        total += product // 36 + product % 36
        factor = 2 if factor == 1 else 1
    return CHECKSUM_ALPHABET[(36 - total % 36) % 36]


def validate_gstin(value: str | None, *, checksum: bool = True) -> tuple[bool, str | None]:
    """Validate a GSTIN, returning ``(ok, reason)``.

    ``reason`` is one of ``None``, ``"missing"``, ``"format"`` or ``"checksum"``.
    """
    if value is None or not value.strip():
        return False, "missing"
    normalised = value.strip().upper()
    if not GSTIN_PATTERN.fullmatch(normalised):
        return False, "format"
    if checksum and gstin_checksum(normalised[:14]) != normalised[14]:
        return False, "checksum"
    return True, None


__all__ = [
    "CHECKSUM_ALPHABET",
    "GSTIN_PATTERN",
    "gstin_checksum",
    "validate_gstin",
    "validate_gstin_format",
]
