"""Privacy-first logging filter that redacts row-level data and PII."""

from __future__ import annotations

import logging
import re

_BM_PATTERN = re.compile(r"\bBM-\d{8}_\d{3}\b", re.IGNORECASE)
_RQO_ID_PATTERN = re.compile(r"\bRQONE\d{8}\b", re.IGNORECASE)
_ROW_DATA_MARKERS = re.compile(r"(?i)\b(assignee|account\s*number|cell_value|row_data|title=)\b")


def redact_sensitive_text(text: str) -> str:
    """Redact BM numbers, RQO IDs, and potential row-level markers from log text."""
    redacted = _BM_PATTERN.sub("[REDACTED_BM]", text)
    redacted = _RQO_ID_PATTERN.sub("[REDACTED_WI]", redacted)
    return redacted


class PrivacyLogFilter(logging.Filter):
    """Logging filter that strips BM numbers, WI IDs, and blocks row-level dumps."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if _ROW_DATA_MARKERS.search(message):
            record.msg = "[REDACTED: potential row-level data suppressed]"
            record.args = ()
            return True

        sanitized = redact_sensitive_text(message)
        if sanitized != message:
            record.msg = sanitized
            record.args = ()
        return True


def configure_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure the billability logger with the privacy filter attached."""
    logger = logging.getLogger("billability")
    logger.setLevel(level)
    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        handler.setFormatter(formatter)
        handler.addFilter(PrivacyLogFilter())
        logger.addHandler(handler)
    else:
        for existing in logger.handlers:
            if not any(isinstance(f, PrivacyLogFilter) for f in existing.filters):
                existing.addFilter(PrivacyLogFilter())
    return logger
