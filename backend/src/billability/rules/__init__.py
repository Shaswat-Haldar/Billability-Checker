"""Billability rules package (imports all built-in rules to populate registry)."""

from billability.rules.base import EvaluationContext, Rule
from billability.rules.capacity_models import (
    CapacityCheckResult,
    CapacityModel,
    FTEBand,
    FTEBandCapacityModel,
)
from billability.rules.r1_bm_present import BMPresentRule
from billability.rules.r2_bm_rg import BMHasResourceGroupRule
from billability.rules.r3_mcr_status import MCRStatusInRule
from billability.rules.r4_planned_effort import PlannedExceedsRQ1Rule
from billability.rules.r5a_mcr_runway import MCREndRunwayRule
from billability.rules.r5b_effort_window import EffortFitsWindowRule
from billability.rules.registry import create_rule, register_rule, registered_rule_types

__all__ = [
    "BMHasResourceGroupRule",
    "BMPresentRule",
    "CapacityCheckResult",
    "CapacityModel",
    "EffortFitsWindowRule",
    "EvaluationContext",
    "FTEBand",
    "FTEBandCapacityModel",
    "MCREndRunwayRule",
    "MCRStatusInRule",
    "PlannedExceedsRQ1Rule",
    "Rule",
    "create_rule",
    "register_rule",
    "registered_rule_types",
]
