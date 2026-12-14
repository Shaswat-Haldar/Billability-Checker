"""Formula-injection and control-character sanitisation for Excel exports."""

from __future__ import annotations

import re

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_excel_cell(value: object) -> str:
    """Strip control chars and neutralize Excel formula injection."""
    if value is None:
        return ""
    text = _CONTROL_CHARS.sub("", str(value))
    if not text:
        return ""
    if text.startswith(_FORMULA_PREFIXES) or text.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text
