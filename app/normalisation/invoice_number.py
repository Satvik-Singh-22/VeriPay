"""Invoice-number normalisation key.

``INV-1042``, ``INV 1042`` and ``inv1042`` all map to ``INV1042``. Leading
zeros in numeric runs are removed, but a run is never removed entirely.
"""

from __future__ import annotations

import re
import unicodedata

_NON_ALNUM = re.compile(r"[^A-Z0-9]+")
_DIGIT_RUN = re.compile(r"\d+")


def _strip_run(match: re.Match[str]) -> str:
    run = match.group(0)
    stripped = run.lstrip("0")
    return stripped or "0"


def invoice_number_key(value: str | None) -> str | None:
    """Return the normalised key for an invoice number, or ``None`` when empty."""
    if value is None:
        return None
    text = unicodedata.normalize("NFKC", value)
    text = text.upper()
    text = _NON_ALNUM.sub("", text)
    if not text:
        return None
    return _DIGIT_RUN.sub(_strip_run, text)


__all__ = ["invoice_number_key"]
