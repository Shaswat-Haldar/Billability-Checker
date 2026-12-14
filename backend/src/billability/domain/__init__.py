"""Domain models and typed exceptions."""

from billability.domain.exceptions import (
    BillabilityError,
    ConfigError,
    DataValidationError,
    RuleExecutionError,
)
from billability.domain.models import (
    BMRecord,
    BMVerdict,
    DataQualityFinding,
    DataQualitySeverity,
    RuleOutcome,
    RuleSeverity,
    RuleStatus,
    RunMetadata,
    RunResult,
    Verdict,
    WIVerdict,
    WorkItem,
)

__all__ = [
    "BMRecord",
    "BMVerdict",
    "BillabilityError",
    "ConfigError",
    "DataQualityFinding",
    "DataQualitySeverity",
    "DataValidationError",
    "RuleExecutionError",
    "RuleOutcome",
    "RuleSeverity",
    "RuleStatus",
    "RunMetadata",
    "RunResult",
    "Verdict",
    "WIVerdict",
    "WorkItem",
]
