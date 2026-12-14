"""Base classes and context for pure, side-effect-free billability rules."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from billability.config.schema import RuleConfig, RulesetConfig
from billability.domain.models import BMRecord, RuleOutcome, WorkItem


@dataclass(frozen=True)
class EvaluationContext:
    """Immutable context passed to every rule during evaluation."""

    ruleset: RulesetConfig
    work_items: tuple[WorkItem, ...]
    bm_records: dict[str, BMRecord]
    reference_date: date
    bm_demand_sums: dict[str, Decimal] = field(default_factory=dict)
    bm_wi_counts: dict[str, int] = field(default_factory=dict)
    holidays: frozenset[date] = frozenset()


class Rule(ABC):
    """Abstract base class for all billability rules."""

    rule_type: str = ""

    def __init__(self, cfg: RuleConfig) -> None:
        self.cfg = cfg
        self.id = cfg.id

    @abstractmethod
    def evaluate(self, ctx: EvaluationContext) -> list[RuleOutcome]:
        """Evaluate the rule purely against ctx and return outcomes."""
