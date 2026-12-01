"""Logging with invoice-content scrubbing (Hard rule 11).

Application logs carry ids, stages, actors, results and reason codes only. The
scrubbing filter is defence in depth: it redacts known sensitive keys and
patterns from any record that reaches a handler, including third-party logs.
"""

from __future__ import annotations

import logging
import re
from typing import Any

_REDACTED = "[redacted]"

_SENSITIVE_KEY_PARTS: tuple[str, ...] = (
    "vendor",
    "gstin",
    "gst_in",
    "tax_id",
    "invoice_number",
    "invoice_date",
    "line_item",
    "description",
    "amount",
    "subtotal",
    "grand_total",
    "line_total",
    "total_value",
    "bank",
    "account",
    "authorization",
    "cookie",
    "password",
    "secret",
    "token",
    "session",
)

_GSTIN_RE = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]+")
_AMOUNT_RE = re.compile(r"(?<![\w.])(?:₹|Rs\.?|INR|\$|USD|€|EUR|£|GBP)?\s?\d[\d,]*\.\d{1,2}\b")
_INVOICE_NUMBER_RE = re.compile(
    r"(?i)\b(?:invoice|inv)[\s.#:-]*[A-Z0-9][A-Z0-9/\-]*\d[A-Z0-9/\-]*"
)
_PO_NUMBER_RE = re.compile(
    r"(?i)\b(?:purchase\s+order|po)[\s.#:-]+[A-Z0-9][A-Z0-9/\-]*\d[A-Z0-9/\-]*"
)
_COMPANY_RE = re.compile(
    r"\b(?:[A-Z][A-Za-z0-9&.'-]*\s+){1,5}"
    r"(?:Pvt|Private|Ltd|Limited|LLP|Inc|LLC|Corp|Corporation|"
    r"Traders|Supplies|Enterprises|Industries|Components)\b\.?"
)


def scrub_text(text: str) -> str:
    """Redact source-verifiable invoice content from a free-text string."""
    text = _BEARER_RE.sub("Bearer " + _REDACTED, text)
    text = _GSTIN_RE.sub(_REDACTED, text)
    text = _INVOICE_NUMBER_RE.sub(_REDACTED, text)
    text = _PO_NUMBER_RE.sub(_REDACTED, text)
    text = _COMPANY_RE.sub(_REDACTED, text)
    text = _AMOUNT_RE.sub(_REDACTED, text)
    return text


def _is_sensitive(key: str) -> bool:
    lowered = key.lower()
    return any(part in lowered for part in _SENSITIVE_KEY_PARTS)


def scrub_value(value: Any) -> Any:
    """Recursively redact sensitive dictionary keys and their values."""
    if isinstance(value, dict):
        return {
            key: (_REDACTED if _is_sensitive(str(key)) else scrub_value(item))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return type(value)(scrub_value(item) for item in value)
    if isinstance(value, str):
        return scrub_text(value)
    return value


class LogScrubbingFilter(logging.Filter):
    """Redact invoice content from log messages, arguments and extras."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = scrub_text(record.msg)
        elif isinstance(record.msg, (dict, list, tuple)):
            record.msg = scrub_value(record.msg)
        if record.args:
            record.args = scrub_value(record.args)
        # ``extra=`` values land as attributes on the record.
        for key, value in list(vars(record).items()):
            if key in {"msg", "args"} or key.startswith("_"):
                continue
            if _is_sensitive(key):
                setattr(record, key, _REDACTED)
            elif isinstance(value, str):
                setattr(record, key, scrub_text(value))
        return True


def configure_logging(level: int = logging.INFO) -> None:
    """Attach the scrubbing filter to existing and future root handlers."""
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    scrubbing = LogScrubbingFilter()
    for handler in root.handlers:
        if not any(isinstance(existing, LogScrubbingFilter) for existing in handler.filters):
            handler.addFilter(scrubbing)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "sqlalchemy.engine"):
        logger = logging.getLogger(name)
        if not any(isinstance(existing, LogScrubbingFilter) for existing in logger.filters):
            logger.addFilter(scrubbing)


def log_pipeline_event(
    logger: logging.Logger,
    *,
    invoice_id: str,
    stage: str,
    actor: str,
    result: str,
    reason_code: str | None = None,
) -> None:
    """Log one pipeline fact using identifiers and codes only."""
    logger.info(
        "pipeline event invoice_id=%s stage=%s actor=%s result=%s reason_code=%s",
        invoice_id,
        stage,
        actor,
        result,
        reason_code or "-",
    )


__all__ = [
    "LogScrubbingFilter",
    "configure_logging",
    "log_pipeline_event",
    "scrub_text",
    "scrub_value",
]
