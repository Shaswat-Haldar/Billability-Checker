"""R2: BM Number is mapped to the required Resource Groups in the MCR plan."""

from __future__ import annotations

from billability.domain.models import RuleOutcome, RuleStatus
from billability.rules.base import EvaluationContext, Rule
from billability.rules.registry import register_rule


def _format_rg_list(rgs: frozenset[str], limit: int = 10) -> str:
    sorted_rgs = sorted(rgs)
    if len(sorted_rgs) <= limit:
        return ", ".join(sorted_rgs)
    shown = ", ".join(sorted_rgs[:limit])
    return f"{shown}, +{len(sorted_rgs) - limit} more"


@register_rule
class BMHasResourceGroupRule(Rule):
    """Checks that each BM Number exists in the MCR plan and maps to required RGs."""

    rule_type = "bm_has_resource_group"

    def evaluate(self, ctx: EvaluationContext) -> list[RuleOutcome]:
        rg_ref_key = str(self.cfg.params.get("rg_ref", "required_rg_ids"))
        if rg_ref_key == "required_rg_ids":
            required_rgs = [str(x) for x in ctx.ruleset.reference_data.required_rg_ids]
        else:
            required_rgs = [str(x) for x in self.cfg.params.get("required_rg_ids", [])]

        match_mode = str(self.cfg.params.get("match_mode", "any")).lower()
        required_set = set(required_rgs)
        rg_label = "/".join(required_rgs)

        outcomes: list[RuleOutcome] = []
        for wi in ctx.work_items:
            for bm in wi.bm_numbers:
                bm_rec = ctx.bm_records.get(bm)
                if bm_rec is None:
                    outcomes.append(
                        RuleOutcome(
                            rule_id=self.id,
                            wi_id=wi.wi_id,
                            bm_number=bm,
                            status=RuleStatus.FAIL,
                            severity=self.cfg.severity,
                            comment=f"{self.id}: {bm} not found in MCR plan",
                        )
                    )
                    continue

                matched = required_set & bm_rec.resource_groups
                if match_mode == "all":
                    passed = required_set.issubset(bm_rec.resource_groups)
                else:
                    passed = len(matched) > 0

                mapped_summary = _format_rg_list(bm_rec.resource_groups)
                if not passed:
                    if match_mode == "all":
                        missing_rgs = "/".join(r for r in required_rgs if r not in matched)
                        msg = (
                            f"{self.id}: {bm} is missing RG {missing_rgs} "
                            f"(mapped RGs: {mapped_summary or 'none'})"
                        )
                    else:
                        msg = (
                            f"{self.id}: {bm} has none of RG {rg_label} "
                            f"(mapped RGs: {mapped_summary or 'none'})"
                        )
                    outcomes.append(
                        RuleOutcome(
                            rule_id=self.id,
                            wi_id=wi.wi_id,
                            bm_number=bm,
                            status=RuleStatus.FAIL,
                            severity=self.cfg.severity,
                            comment=msg,
                            details={"mapped_rgs": mapped_summary},
                        )
                    )
                else:
                    outcomes.append(
                        RuleOutcome(
                            rule_id=self.id,
                            wi_id=wi.wi_id,
                            bm_number=bm,
                            status=RuleStatus.PASS,
                            severity=self.cfg.severity,
                            details={"mapped_rgs": mapped_summary},
                        )
                    )

        return outcomes
