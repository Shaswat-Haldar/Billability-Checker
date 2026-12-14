"""Pydantic v2 configuration schemas for rulesets and application settings."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from billability.domain.models import RuleSeverity


class RulesetHeader(BaseModel):
    """Metadata identifying a ruleset."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1)
    version: int = Field(ge=1)
    description: str = ""


class RQOSchemaMapping(BaseModel):
    """Column and sheet mapping for RQO exports."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    wi_id: str = "ID"
    wi_type: str = "Type"
    title: str = "Title"
    bm_number: str = "Account Number"
    rq1_effort: str = "RQ1 Effort"
    lc_state: str = "LC-State"
    assignee: str = "Assignee"
    include_sheets: list[str] = Field(default_factory=list)
    exclude_sheets: list[str] = Field(default_factory=lambda: ["Team_Availability", "Load_Curve"])


class MCRSchemaMapping(BaseModel):
    """Column mapping for MCR plan workbooks."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    mcr_id: str = "MCR ID"
    resource_group_id: str = "Resource Group ID"
    status: str = "MCR ID Status"
    planned_effort: str = "Planned Efforts"
    start_date: str = "MCR Start Date"
    end_date: str = "MCR End Date"
    record_date: str = "Record Date"
    unit: str = "Unit of Measure"
    expected_unit: str = "H"


class SchemaMappingConfig(BaseModel):
    """Combined RQO and MCR schema mappings."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rqo: RQOSchemaMapping = Field(default_factory=RQOSchemaMapping)
    mcr: MCRSchemaMapping = Field(default_factory=MCRSchemaMapping)


class ReferenceDataConfig(BaseModel):
    """Reference datasets referenced by rules."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    required_rg_ids: list[str] = Field(default_factory=list)


class RuleConfig(BaseModel):
    """Configuration for a single billability rule."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1)
    name: str = ""
    type: str = Field(min_length=1)
    enabled: bool = True
    severity: RuleSeverity = RuleSeverity.ERROR
    depends_on: list[str] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)


class OutputConfig(BaseModel):
    """Output and data-quality display configuration."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    include_assignee: bool = True
    max_comment_length: int = Field(default=500, ge=50, le=5000)
    stale_after_days: int = Field(default=30, ge=1)


class RulesetConfig(BaseModel):
    """Complete validated ruleset configuration loaded from YAML."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ruleset: RulesetHeader
    schema_mapping: SchemaMappingConfig = Field(default_factory=SchemaMappingConfig)
    bm_pattern: str = r"BM-\d{8}_\d{3}"
    reference_data: ReferenceDataConfig = Field(default_factory=ReferenceDataConfig)
    rules: list[RuleConfig] = Field(min_length=1)
    output: OutputConfig = Field(default_factory=OutputConfig)

    @model_validator(mode="after")
    def _validate_rules_graph(self) -> RulesetConfig:
        seen_ids: set[str] = set()
        for rule in self.rules:
            if rule.id in seen_ids:
                raise ValueError(f"Duplicate rule id: {rule.id!r}")
            seen_ids.add(rule.id)

        deps_map: dict[str, list[str]] = {r.id: list(r.depends_on) for r in self.rules}
        for rule_id, deps in deps_map.items():
            for dep in deps:
                if dep not in deps_map:
                    raise ValueError(f"Rule {rule_id!r} depends on unknown rule {dep!r}")
                if dep == rule_id:
                    raise ValueError(f"Rule {rule_id!r} cannot depend on itself")

        # Cycle detection via 3-color DFS (0=unvisited, 1=visiting, 2=visited)
        state: dict[str, int] = {r.id: 0 for r in self.rules}

        def dfs(node: str) -> None:
            state[node] = 1
            for nxt in deps_map[node]:
                if state[nxt] == 1:
                    raise ValueError(f"Dependency cycle detected involving rule {nxt!r}")
                if state[nxt] == 0:
                    dfs(nxt)
            state[node] = 2

        for r in self.rules:
            if state[r.id] == 0:
                dfs(r.id)

        return self


class AppSettings(BaseSettings):
    """Runtime application settings (environment-configurable)."""

    model_config = SettingsConfigDict(env_prefix="BILLABILITY_", extra="ignore")

    host: str = "127.0.0.1"
    port: int = 8000
    max_upload_bytes: int = 50 * 1024 * 1024  # 50 MB
    max_rows: int = 500_000
    max_uncompressed_bytes: int = 250 * 1024 * 1024  # 250 MB zip-bomb guard
    max_compression_ratio: float = 100.0
    report_ttl_seconds: int = 900  # 15 minutes
    rate_limit_uploads_per_minute: int = 20
    default_ruleset_path: Path = Path("config/default_ruleset.yaml")
    audit_log_path: Path = Path("logs/audit.jsonl")
    holidays_file: Path | None = None
