"""Text, BM Number, numeric, and date normalisers with error capture."""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

_HIDDEN_WS_PATTERN = re.compile(r"[\u00a0\u200b\u200c\u200d\ufeff\t\r\n]+")
_MULTI_WS_PATTERN = re.compile(r"\s+")
_QUANT_3 = Decimal("0.001")


def normalize_text(value: Any) -> str:
    """Normalise a cell value to a clean string (hidden chars -> space, collapsed, trimmed)."""
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    text = str(value)
    if text.lower() in {"nan", "none", "nat"}:
        return ""
    text = _HIDDEN_WS_PATTERN.sub(" ", text)
    text = _MULTI_WS_PATTERN.sub(" ", text).strip()
    return text


def parse_bm_cell(
    value: Any,
    bm_pattern: str = r"BM-\d{8}_\d{3}",
) -> tuple[tuple[str, ...], tuple[str, ...], str]:
    """Extract valid BM Numbers and malformed tokens from an Account Number cell.

    Returns:
        (valid_bms, malformed_tokens, normalized_raw)
    """
    raw = normalize_text(value).upper()
    if not raw:
        return (), (), ""

    pattern = re.compile(bm_pattern, re.IGNORECASE)
    valid_matches = [m.group(0).upper() for m in pattern.finditer(raw)]
    # Remove valid matches from raw to check if any leftover malformed tokens exist
    remainder = pattern.sub(" ", raw)
    leftover_tokens = [tok for tok in remainder.split() if tok]

    # Deduplicate valid matches while preserving order
    deduped_valid = tuple(dict.fromkeys(valid_matches))
    malformed = tuple(dict.fromkeys(leftover_tokens))
    return deduped_valid, malformed, raw


def parse_decimal(value: Any) -> tuple[Decimal | None, bool]:
    """Parse a numeric cell to Decimal (rounded to 3 decimal places).

    Returns:
        (parsed_decimal_or_none, is_invalid)
        Blank/NaN returns (None, False). Non-numeric text returns (None, True).
    """
    if value is None:
        return None, False
    if isinstance(value, Decimal):
        if value.is_nan():
            return None, False
        return value.quantize(_QUANT_3, rounding=ROUND_HALF_UP), False
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None, False
        return Decimal(str(value)).quantize(_QUANT_3, rounding=ROUND_HALF_UP), False
    if isinstance(value, int) and not isinstance(value, bool):
        return Decimal(value).quantize(_QUANT_3, rounding=ROUND_HALF_UP), False

    text = normalize_text(value).replace(",", "")
    if not text:
        return None, False
    try:
        dec = Decimal(text)
    except InvalidOperation:
        return None, True
    if dec.is_nan() or dec.is_infinite():
        return None, True
    return dec.quantize(_QUANT_3, rounding=ROUND_HALF_UP), False


def parse_date(value: Any) -> tuple[date | None, bool]:
    """Parse a cell value into a datetime.date.

    Returns:
        (parsed_date_or_none, is_invalid)
        Blank/NaN returns (None, False). Unparseable returns (None, True).
    """
    if value is None:
        return None, False
    if isinstance(value, datetime):
        return value.date(), False
    if isinstance(value, date):
        return value, False
    if isinstance(value, float) and math.isnan(value):
        return None, False

    text = normalize_text(value)
    if not text:
        return None, False

    # Strip time portion if ISO timestamp e.g. "2026-09-24 00:00:00"
    date_part = text.split(" ")[0]
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(date_part, fmt).date(), False
        except ValueError:
            continue

    return None, True
