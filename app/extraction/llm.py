"""Optional LLM extractor interface.

An LLM may only propose *values to look for*. Every proposal is still checked
against the source text, and an LLM never sets a decision. The default pipeline
does not use an LLM at all.
"""

from __future__ import annotations

from typing import Protocol


class LLMExtractor(Protocol):
    """Interface for an optional extraction assistant."""

    name: str

    def extract(self, text: str, field_paths: list[str]) -> dict[str, str]:
        """Return raw candidate values keyed by canonical field path."""
        ...


__all__ = ["LLMExtractor"]
