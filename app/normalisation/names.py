"""Vendor-name cleaning and matching keys.

The key is used for alias lookup. Legal suffixes are removed so
``ABC Supplies Pvt Ltd`` and ``ABC Supplies Private Limited`` share a key, but
two genuinely similar names are never merged without an explicit alias.
"""

from __future__ import annotations

import re
import unicodedata

_LEGAL_SUFFIXES = (
    "PRIVATE LIMITED",
    "PVT LIMITED",
    "PVT LTD",
    "PRIVATE LTD",
    "PUBLIC LIMITED",
    "LIMITED",
    "LTD",
    "LLP",
    "LLC",
    "INCORPORATED",
    "INC",
    "CORPORATION",
    "CORP",
    "COMPANY",
    "CO",
    "PLC",
    "PVT",
)
_NON_ALNUM = re.compile(r"[^A-Z0-9 ]+")


def normalise_vendor_name(name: str | None) -> str | None:
    """Return a clean, uppercase vendor name with punctuation removed."""
    if name is None:
        return None
    text = unicodedata.normalize("NFKC", name)
    text = text.replace("&", " AND ")
    text = text.upper()
    text = _NON_ALNUM.sub(" ", text)
    text = " ".join(text.split())
    return text or None


def vendor_name_key(name: str | None) -> str | None:
    """Return a matching key with legal suffixes stripped."""
    normalised = normalise_vendor_name(name)
    if normalised is None:
        return None

    changed = True
    while changed:
        changed = False
        for suffix in _LEGAL_SUFFIXES:
            if normalised == suffix:
                continue
            if normalised.endswith(f" {suffix}"):
                normalised = normalised[: -(len(suffix) + 1)].strip()
                changed = True
                break
    return normalised or None


__all__ = ["normalise_vendor_name", "vendor_name_key"]
