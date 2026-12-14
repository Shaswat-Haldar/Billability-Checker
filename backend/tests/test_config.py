"""Unit tests for ruleset configuration schema and YAML loader."""

from __future__ import annotations

from pathlib import Path

import pytest

from billability.config.loader import load_ruleset
from billability.domain.exceptions import ConfigError


def test_load_default_ruleset() -> None:
    cfg = load_ruleset(Path("config/default_ruleset.yaml"))
    assert cfg.ruleset.id == "epm_default"
    assert cfg.ruleset.version == 1
    assert len(cfg.rules) == 6
    assert cfg.reference_data.required_rg_ids == ["1040205", "1040201", "1020550"]


def test_reject_unknown_keys(tmp_path: Path) -> None:
    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text(
        """
ruleset:
  id: test
  version: 1
unknown_top_key: 123
rules:
  - id: R1
    type: bm_present
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="unknown_top_key"):
        load_ruleset(bad_yaml)


def test_reject_duplicate_rule_ids(tmp_path: Path) -> None:
    dup_yaml = tmp_path / "dup.yaml"
    dup_yaml.write_text(
        """
ruleset:
  id: test
  version: 1
rules:
  - id: R1
    type: bm_present
  - id: R1
    type: bm_present
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="Duplicate rule id"):
        load_ruleset(dup_yaml)


def test_reject_unknown_dependency(tmp_path: Path) -> None:
    unknown_dep = tmp_path / "unknown_dep.yaml"
    unknown_dep.write_text(
        """
ruleset:
  id: test
  version: 1
rules:
  - id: R2
    type: bm_has_resource_group
    depends_on: [R99]
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="unknown rule"):
        load_ruleset(unknown_dep)


def test_reject_dependency_cycle(tmp_path: Path) -> None:
    cycle_yaml = tmp_path / "cycle.yaml"
    cycle_yaml.write_text(
        """
ruleset:
  id: test
  version: 1
rules:
  - id: R1
    type: bm_present
    depends_on: [R2]
  - id: R2
    type: bm_has_resource_group
    depends_on: [R1]
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="cycle"):
        load_ruleset(cycle_yaml)


def test_missing_file_raises_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_ruleset(tmp_path / "nonexistent.yaml")


def test_invalid_yaml_syntax_raises_config_error(tmp_path: Path) -> None:
    bad = tmp_path / "syntax.yaml"
    bad.write_text("ruleset:\n  id: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError, match="Invalid YAML"):
        load_ruleset(bad)
