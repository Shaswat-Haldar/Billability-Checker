"""YAML ruleset loader using yaml.safe_load only."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import ValidationError

from billability.config.schema import RulesetConfig
from billability.domain.exceptions import ConfigError


def load_ruleset(path: Path) -> RulesetConfig:
    """Load and validate a YAML ruleset configuration file.

    Raises:
        ConfigError: If the file cannot be read, parsed, or validated.
    """
    if not path.is_file():
        raise ConfigError(f"Ruleset file not found: {path}")

    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"Failed to read ruleset file {path}: {exc}") from exc

    try:
        data = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML in ruleset {path}: {exc}") from exc

    if not isinstance(data, dict):
        raise ConfigError(f"Ruleset {path} must be a YAML mapping at top level.")

    try:
        return RulesetConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"Invalid ruleset configuration in {path}:\n{exc}") from exc
