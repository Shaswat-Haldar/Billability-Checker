"""Unit tests for the privacy logging filter."""

from __future__ import annotations

import logging

import pytest

from billability.security.logging_filter import PrivacyLogFilter, redact_sensitive_text


def test_redact_bm_and_wi_ids() -> None:
    raw = "Failed check for RQONE00002454 on BM-00101099_003"
    redacted = redact_sensitive_text(raw)
    assert "RQONE00002454" not in redacted
    assert "BM-00101099_003" not in redacted
    assert "[REDACTED_WI]" in redacted
    assert "[REDACTED_BM]" in redacted


def test_logging_filter_suppresses_row_data(caplog: pytest.LogCaptureFixture) -> None:  # type: ignore[name-defined]
    logger = logging.getLogger("billability.test_privacy")
    logger.setLevel(logging.INFO)
    logger.addFilter(PrivacyLogFilter())

    with caplog.at_level(logging.INFO, logger="billability.test_privacy"):
        logger.info("Processing BM-00101099_003 for RQONE12345678")
        logger.info("Assignee=Jane Doe in row_data")

    messages = [rec.getMessage() for rec in caplog.records]
    assert all("BM-00101099_003" not in m for m in messages)
    assert all("RQONE12345678" not in m for m in messages)
    assert all("Jane Doe" not in m for m in messages)


def test_configure_logging_attaches_privacy_filter() -> None:
    from billability.security.logging_filter import configure_logging

    logger = configure_logging()
    assert any(isinstance(f, PrivacyLogFilter) for h in logger.handlers for f in h.filters)
