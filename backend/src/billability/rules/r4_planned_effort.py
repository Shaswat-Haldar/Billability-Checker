"""R4: Planned Effort > RQ1 Effort."""

from __future__ import annotations

from decimal import Decimal

from billability.domain.models import RuleOutcome, RuleStatus
from billability.rules.base import EvaluationContext, Rule
from billability.rules.registry import register_rule


def _fmt_hours(val: Decimal) -> str:
    normalized = val.normalize()
    text = f"{normalized:,.3f}".rstrip("0").rstrip(".")
    return text if text != "-0" else "0"


@register_rule
class PlannedExceedsRQ1Rule(Rule):
    """Checks that MCR Planned Effort covers RQ1 Effort demand."""

    rule_type = "planned_exceeds_rq1"

    def evaluate(self, ctx: EvaluationContext) -> list[RuleOutcome]:
        comparison = str(self.cfg.params.get("comparison", "gt")).lower()
        planned_scope = str(self.cfg.params.get("planned_scope", "target_rgs")).lower()
        aggregation = str(self.cfg.params.get("aggregation", "per_bm_sum")).lower()
        missing_rq1 = str(self.cfg.params.get("missing_rq1", "treat_as_na")).lower()

        rg_label = "/".join(str(x) for x in ctx.ruleset.reference_data.required_rg_ids)
        scope_label = f"RG {rg_label}" if planned_scope == "target_rgs" else "all RGs"

        outcomes: list[RuleOutcome] = []
        for wi in ctx.work_items:
            if not wi.bm_numbers:
                continue

            if wi.rq1_effort is None and missing_rq1 == "treat_as_na":
                for bm in wi.bm_numbers:
                    outcomes.append(
                        RuleOutcome(
                            rule_id=self.id,
                            wi_id=wi.wi_id,
                            bm_number=bm,
                            status=RuleStatus.NA,
                            severity=self.cfg.severity,
                            warnings=(f"{self.id}: RQ1 Effort empty, cannot compare",),
                        )
                    )
                continue

            item_rq1 = wi.rq1_effort if wi.rq1_effort is not None else Decimal("0")

            # Multi-BM work item: compare WI RQ1 against combined planned effort of its BMs
            if len(wi.bm_numbers) > 1:
                combined_planned = Decimal("0")
                for bm in wi.bm_numbers:
                    rec = ctx.bm_records.get(bm)
                    if rec is not None:
                        combined_planned += (
                            rec.planned_effort_target_rgs
                            if planned_scope == "target_rgs"
                            else rec.planned_effort_all_rgs
                        )
                passed = (
                    combined_planned >= item_rq1
                    if comparison == "ge"
                    else combined_planned > item_rq1
                )
                op_str = "<" if comparison == "ge" else "<="
                bm_list = ", ".join(wi.bm_numbers)
                warn_msg = f"{self.id}: effort cannot be split across multiple BMs"
                for bm in wi.bm_numbers:
                    if passed:
                        outcomes.append(
                            RuleOutcome(
                                rule_id=self.id,
                                wi_id=wi.wi_id,
                                bm_number=bm,
                                status=RuleStatus.PASS,
                                severity=self.cfg.severity,
                                warnings=(warn_msg,),
                                details={
                                    "planned_effort": str(combined_planned),
                                    "bm_rq1_demand": str(item_rq1),
                                    "item_rq1": str(item_rq1),
                                },
                            )
                        )
                    else:
                        outcomes.append(
                            RuleOutcome(
                                rule_id=self.id,
                                wi_id=wi.wi_id,
                                bm_number=bm,
                                status=RuleStatus.FAIL,
                                severity=self.cfg.severity,
                                comment=(
                                    f"{self.id}: Combined planned {_fmt_hours(combined_planned)} h "
                                    f"{op_str} RQ1 {_fmt_hours(item_rq1)} h on {bm_list} "
                                    f"(scope: {scope_label})"
                                ),
                                warnings=(warn_msg,),
                                details={
                                    "planned_effort": str(combined_planned),
                                    "bm_rq1_demand": str(item_rq1),
                                    "item_rq1": str(item_rq1),
                                },
                            )
                        )
                continue

            # Single-BM work item
            bm = wi.bm_numbers[0]
            rec = ctx.bm_records.get(bm)
            if rec is None:
                outcomes.append(
                    RuleOutcome(
                        rule_id=self.id,
                        wi_id=wi.wi_id,
                        bm_number=bm,
                        status=RuleStatus.SKIPPED,
                        severity=self.cfg.severity,
                    )
                )
                continue

            planned = (
                rec.planned_effort_target_rgs
                if planned_scope == "target_rgs"
                else rec.planned_effort_all_rgs
            )

            if aggregation == "per_bm_sum":
                demand = ctx.bm_demand_sums.get(bm, item_rq1)
                wi_count = ctx.bm_wi_counts.get(bm, 1)
                demand_label = f"RQ1 demand {_fmt_hours(demand)} h on {bm} ({wi_count} WIs"
            else:
                demand = item_rq1
                demand_label = f"RQ1 {_fmt_hours(demand)} h on {bm} (per-item"

            passed = planned >= demand if comparison == "ge" else planned > demand
            op_str = "<" if comparison == "ge" else "<="

            details = {
                "planned_effort": str(planned),
                "bm_rq1_demand": str(demand),
                "item_rq1": str(item_rq1),
            }

            if passed:
                outcomes.append(
                    RuleOutcome(
                        rule_id=self.id,
                        wi_id=wi.wi_id,
                        bm_number=bm,
                        status=RuleStatus.PASS,
                        severity=self.cfg.severity,
                        details=details,
                    )
                )
            else:
                outcomes.append(
                    RuleOutcome(
                        rule_id=self.id,
                        wi_id=wi.wi_id,
                        bm_number=bm,
                        status=RuleStatus.FAIL,
                        severity=self.cfg.severity,
                        comment=(
                            f"{self.id}: Planned {_fmt_hours(planned)} h {op_str} "
                            f"{demand_label}, scope: {scope_label})"
                        ),
                        details=details,
                    )
                )

        return outcomes
