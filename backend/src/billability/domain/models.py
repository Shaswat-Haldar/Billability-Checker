"""Typed domain models for work items, MCR aggregates, rule outcomes, and verdicts."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class RuleStatus(StrEnum):
    """Possible evaluation states for a rule on a (WI, BM) pair or WI."""

    PASS = "PASS"
    FAIL = "FAIL"
    WARN = "WARN"
    SKIPPED = "SKIPPED"
    NA = "N/A"
    ERROR = "ERROR"


class RuleSeverity(StrEnum):
    """Severity of a configured rule."""

    ERROR = "error"
    WARNING = "warning"


class DataQualitySeverity(StrEnum):
    """Severity of a data-quality finding."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class Verdict(StrEnum):
    """Overall billability verdict."""

    OK = "OK"
    NOT_OK = "NOT OK"


class WorkItem(BaseModel):
    """Normalized work item extracted from the RQO export."""

    model_config = ConfigDict(frozen=True)

    wi_id: str
    wi_type: str
    title: str
    raw_bm_cell: str
    bm_numbers: tuple[str, ...]
    malformed_bms: tuple[str, ...] = ()
    rq1_effort: Decimal | None = None
    lc_state: str = ""
    assignee: str = ""
    source_sheet: str = ""


class BMRecord(BaseModel):
    """Pre-aggregated MCR plan record for a single BM Number."""

    model_config = ConfigDict(frozen=True)

    bm_number: str
    resource_groups: frozenset[str] = frozenset()
    statuses: frozenset[str] = frozenset()
    planned_effort_target_rgs: Decimal = Decimal("0")
    planned_effort_all_rgs: Decimal = Decimal("0")
    window_start_target_rgs: date | None = None
    window_end_target_rgs: date | None = None
    window_start_all_rgs: date | None = None
    window_end_all_rgs: date | None = None
    dates_vary_target_rgs: bool = False
    dates_vary_all_rgs: bool = False
    row_count: int = 0


class RuleOutcome(BaseModel):
    """Outcome of evaluating one rule on a (work item, optional BM) pair."""

    model_config = ConfigDict(frozen=True)

    rule_id: str
    wi_id: str
    bm_number: str | None = None
    status: RuleStatus
    severity: RuleSeverity
    comment: str = ""
    warnings: tuple[str, ...] = ()
    details: dict[str, str] = Field(default_factory=dict)


class DataQualityFinding(BaseModel):
    """A data-quality issue discovered during ingestion or validation."""

    model_config = ConfigDict(frozen=True)

    code: str
    severity: DataQualitySeverity
    message: str
    sheet: str = ""
    row_ref: str = ""


class WIVerdict(BaseModel):
    """Rolled-up billability verdict for a single work item."""

    model_config = ConfigDict(frozen=True)

    work_item: WorkItem
    verdict: Verdict
    outcomes: tuple[RuleOutcome, ...]
    failed_rules: tuple[str, ...]
    comments: str
    has_warnings: bool = False


class BMVerdict(BaseModel):
    """Rolled-up billability verdict for a single BM Number."""

    model_config = ConfigDict(frozen=True)

    bm_number: str
    verdict: Verdict
    wi_count: int
    ok_count: int
    not_ok_count: int
    failing_rules: tuple[str, ...]
    wi_ids: tuple[str, ...]


class RunMetadata(BaseModel):
    """Metadata for a single validation run (safe for audit logging)."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    timestamp_utc: datetime
    ruleset_id: str
    ruleset_version: int
    engine_version: str
    reference_date: date
    rqo_filename: str
    rqo_sha256: str
    mcr_filename: str
    mcr_sha256: str
    total_wis: int
    ok_count: int
    not_ok_count: int
    warning_wi_count: int
    dq_issue_count: int
    mcr_row_count: int = 0
    mcr_distinct_ids: int = 0
    user: str = "local"


class RunResult(BaseModel):
    """Complete result of a validation run."""

    model_config = ConfigDict(frozen=True)

    metadata: RunMetadata
    wi_verdicts: tuple[WIVerdict, ...]
    bm_verdicts: tuple[BMVerdict, ...]
    data_quality_findings: tuple[DataQualityFinding, ...]
    rule_failure_counts: dict[str, int]
    internal_errors: tuple[str, ...] = ()
