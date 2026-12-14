"""Append-only metadata-only JSON-lines audit logger (never logs row-level data)."""

from __future__ import annotations

import json
from pathlib import Path

from billability.domain.models import RunMetadata


def write_audit_record(audit_path: Path, metadata: RunMetadata) -> None:
    """Append a metadata-only JSON line for a completed run."""
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "timestamp_utc": metadata.timestamp_utc.isoformat(),
        "run_id": metadata.run_id,
        "ruleset_id": metadata.ruleset_id,
        "ruleset_version": metadata.ruleset_version,
        "engine_version": metadata.engine_version,
        "rqo_filename": metadata.rqo_filename,
        "rqo_sha256": metadata.rqo_sha256,
        "mcr_filename": metadata.mcr_filename,
        "mcr_sha256": metadata.mcr_sha256,
        "total_wis": metadata.total_wis,
        "ok_count": metadata.ok_count,
        "not_ok_count": metadata.not_ok_count,
        "warning_wi_count": metadata.warning_wi_count,
        "dq_issue_count": metadata.dq_issue_count,
        "user": metadata.user,
    }
    with audit_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")
