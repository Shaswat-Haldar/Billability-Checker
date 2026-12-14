"""Rule registry mapping YAML rule 'type' strings to Rule subclasses."""

from __future__ import annotations

from billability.config.schema import RuleConfig
from billability.domain.exceptions import ConfigError
from billability.rules.base import Rule

_RULE_REGISTRY: dict[str, type[Rule]] = {}


def register_rule(rule_cls: type[Rule]) -> type[Rule]:
    """Decorator to register a Rule subclass by its rule_type."""
    if not rule_cls.rule_type:
        raise ValueError(f"Rule class {rule_cls.__name__} must define a non-empty rule_type.")
    _RULE_REGISTRY[rule_cls.rule_type] = rule_cls
    return rule_cls


def create_rule(cfg: RuleConfig) -> Rule:
    """Instantiate a registered Rule from a RuleConfig."""
    cls = _RULE_REGISTRY.get(cfg.type)
    if cls is None:
        available = ", ".join(sorted(_RULE_REGISTRY))
        raise ConfigError(
            f"Unknown rule type {cfg.type!r} for rule {cfg.id!r}. Available: {available}"
        )
    return cls(cfg)


def registered_rule_types() -> tuple[str, ...]:
    """Return sorted tuple of registered rule type names."""
    return tuple(sorted(_RULE_REGISTRY))
