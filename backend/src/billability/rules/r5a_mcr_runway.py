"""R5a: MCR period future runway check."""

from __future__ import annotations

import calendar
from datetime import date

from billability.domain.models import RuleOutcome, RuleStatus
from billability.rules.base import EvaluationContext, Rule
from billability.rules.registry import register_rule


def add_months(base: date, months: int) -> date:
    """Add calendar months to a date, clamping day to month end."""
    total_months = (base.year * 12 + (base.month - 1)) + months
    year = total_months // 12
    month = (total_months % 12) + 1
    max_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(base.day, max_day))


@register_rule
class MCREndRunwayRule(Rule):
    """Checks that the MCR window end date has sufficient runway from reference_date."""

    rule_type = "mcr_end_runway"

    def evaluate(self, ctx: EvaluationContext) -> list[RuleOutcome]:
        fail_months = int(self.cfg.params.get("fail_below_months", 2))
        warn_months = int(self.cfg.params.get("warn_below_months", 3))
        sentinel_years = int(self.cfg.params.get("sentinel_years", 10))
        planned_scope = str(self.cfg.params.get("planned_scope", "target_rgs")).lower()

        fail_cutoff = add_months(ctx.reference_date, fail_months)
        warn_cutoff = add_months(ctx.reference_date, warn_months)
        sentinel_cutoff = add_months(ctx.reference_date, sentinel_years * 12)

        outcomes: list[RuleOutcome] = []
        for wi in ctx.work_items:
            for bm in wi.bm_numbers:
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

                w_start = (
                    rec.window_start_target_rgs
                    if planned_scope == "target_rgs"
                    else rec.window_start_all_rgs
                )
                w_end = (
                    rec.window_end_target_rgs
                    if planned_scope == "target_rgs"
                    else rec.window_end_all_rgs
                )
                dates_vary = (
                    rec.dates_vary_target_rgs
                    if planned_scope == "target_rgs"
                    else rec.dates_vary_all_rgs
                )

                warnings: list[str] = []
                if dates_vary:
                    warnings.append(
                        f"R5: start/end dates differ across tasks on {bm}, using earliest/latest"
                    )

                details = {
                    "window_start": w_start.strftime("%d.%m.%Y") if w_start else "",
                    "window_end": w_end.strftime("%d.%m.%Y") if w_end else "",
                }

                if w_end is None:
                    outcomes.append(
                        RuleOutcome(
                            rule_id=self.id,
                            wi_id=wi.wi_id,
                            bm_number=bm,
                            status=RuleStatus.FAIL,
                            severity=self.cfg.severity,
                            comment=f"{self.id}: MCR End Date missing on {bm}",
                            warnings=tuple(warnings),
                            details=details,
                        )
                    )
                    continue

                end_str = w_end.strftime("%d.%m.%Y")
                ref_str = ctx.reference_date.strftime("%d.%m.%Y")

                if w_end > sentinel_cutoff:
                    warnings.append(
                        f"{self.id}: MCR End Date {end_str} exceeds {sentinel_years} years "
                        f"(possible sentinel date) on {bm}"
                    )

                if w_end < fail_cutoff:
                    outcomes.append(
                        RuleOutcome(
                            rule_id=self.id,
                            wi_id=wi.wi_id,
                            bm_number=bm,
                            status=RuleStatus.FAIL,
                            severity=self.cfg.severity,
                            comment=(
                                f"{self.id}: MCR End Date {end_str} is below "
                                f"{fail_months}-month runway from {ref_str} on {bm}"
                            ),
                            warnings=tuple(warnings),
                            details=details,
                        )
                    )
                elif w_end < warn_cutoff:
                    warnings.append(
                        f"{self.id}: MCR End Date {end_str} is under "
                        f"{warn_months}-month runway from {ref_str} on {bm}"
                    )
                    outcomes.append(
                        RuleOutcome(
                            rule_id=self.id,
                            wi_id=wi.wi_id,
                            bm_number=bm,
                            status=RuleStatus.PASS,
                            severity=self.cfg.severity,
                            warnings=tuple(warnings),
                            details=details,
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
                            warnings=tuple(warnings),
                            details=details,
                        )
                    )

        return outcomes
