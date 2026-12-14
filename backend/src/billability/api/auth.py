"""Pluggable authentication dependency (no-op local single-user mode by default)."""

from __future__ import annotations

from fastapi import Request


def get_current_user(request: Request) -> str:
    """Return the authenticated user identity.

    In Phase 1 local single-user mode, returns 'local' unless an authenticating
    reverse proxy sets X-Forwarded-User.
    """
    forwarded = request.headers.get("X-Forwarded-User", "").strip()
    return forwarded if forwarded else "local"
