"""Per-request 0700 temp-directory manager and TTL-bounded in-memory run store."""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from billability.config.schema import RulesetConfig
from billability.domain.models import RunResult


@contextmanager
def request_temp_dir(prefix: str = "billability_") -> Iterator[Path]:
    """Create a 0700 temporary directory and always delete it in finally."""
    tmp = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        with suppress(OSError):
            os.chmod(tmp, 0o700)
        yield tmp
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@dataclass
class StoredRun:
    """In-memory run entry bound to a session and TTL."""

    result: RunResult
    ruleset: RulesetConfig
    session_id: str
    report_bytes: bytes | None
    created_monotonic: float


class InMemoryRunStore:
    """Thread-safe-enough single-process TTL store for run results and reports."""

    def __init__(self, ttl_seconds: int = 900, max_entries: int = 3) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._runs: dict[str, StoredRun] = {}

    def _evict_expired(self) -> None:
        now = time.monotonic()
        expired = [
            rid
            for rid, entry in self._runs.items()
            if (now - entry.created_monotonic) > self.ttl_seconds
        ]
        for rid in expired:
            self._runs.pop(rid, None)

    def put(
        self,
        *,
        run_id: str,
        result: RunResult,
        ruleset: RulesetConfig,
        session_id: str,
        report_bytes: bytes,
    ) -> None:
        self._evict_expired()
        while len(self._runs) >= self.max_entries:
            oldest_key = next(iter(self._runs))
            self._runs.pop(oldest_key, None)
        self._runs[run_id] = StoredRun(
            result=result,
            ruleset=ruleset,
            session_id=session_id,
            report_bytes=report_bytes,
            created_monotonic=time.monotonic(),
        )

    def get(self, run_id: str, session_id: str) -> StoredRun | None:
        self._evict_expired()
        entry = self._runs.get(run_id)
        if entry is None or entry.session_id != session_id:
            return None
        return entry

    def pop_report_bytes(self, run_id: str, session_id: str) -> bytes | None:
        """Return report bytes and clear them from memory after download."""
        entry = self.get(run_id, session_id)
        if entry is None or entry.report_bytes is None:
            return None
        data = entry.report_bytes
        entry.report_bytes = None
        return data


@dataclass(frozen=True)
class CachedDocument:
    """In-memory cached ingested workbook for a session."""

    filename: str
    sha256: str
    ingested_at: datetime
    summary: str
    payload: Any


class InMemoryDocumentCache:
    """Per-session in-memory cache for ingested RQO and MCR workbooks."""

    def __init__(self, max_sessions: int = 3) -> None:
        self.max_sessions = max_sessions
        self._store: dict[str, dict[str, CachedDocument]] = {}

    def get(self, session_id: str, kind: str) -> CachedDocument | None:
        return self._store.get(session_id, {}).get(kind)

    def put(self, session_id: str, kind: str, doc: CachedDocument) -> None:
        if session_id not in self._store:
            while len(self._store) >= self.max_sessions:
                oldest_session = next(iter(self._store))
                self._store.pop(oldest_session, None)
        self._store.setdefault(session_id, {})[kind] = doc

    def clear(self, session_id: str) -> None:
        self._store.pop(session_id, None)
