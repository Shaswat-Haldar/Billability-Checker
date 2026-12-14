"""R5b: Planned effort fits within MCR working-day window."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from billability.domain.models import RuleOutcome, RuleStatus
from billability.rules.base import EvaluationContext, Rule
from billability.rules.capacity_models import FTEBandCapacityModel
from billability.rules.registry import register_rule

_DAY_NAME_TO_WEEKDAY = {
    "MON": 0,
    "TUE": 1,
    "WED": 2,
    "THU": 3,
    "FRI": 4,
    "SAT": 5,
    "SUN": 6,
}


def count_working_days(
    start: date,
    end: date,
    *,
    working_weekdays: frozenset[int],
    holidays: frozenset[date],
) -> int:
    """Count working days in [start, end] inclusive, excluding holidays."""
    if end < start:
        return 0
    total_days = (end - start).days + 1
    full_weeks, remainder = divmod(total_days, 7)
    count = full_weeks * len(working_weekdays)
    start_wd = start.weekday()
    for offset in range(remainder):
        if (start_wd + offset) % 7 in working_weekdays:
            count += 1
    if holidays:
        for h in holidays:
            if start <= h <= end and h.weekday() in working_weekdays:
                count -= 1
    return max(0, count)


@register_rule
class EffortFitsWindowRule(Rule):
    """Checks whether planned effort fits the MCR window using a CapacityModel."""

    rule_type = "effort_fits_window"

    def evaluate(self, ctx: EvaluationContext) -> list[RuleOutcome]:
        hours_per_day = Decimal(str(self.cfg.params.get("hours_per_day", 8.5)))
        planned_scope = str(self.cfg.params.get("planned_scope", "target_rgs")).lower()
        raw_days = self.cfg.params.get("working_days", ["Mon", "Tue", "Wed", "Thu", "Fri"])
        working_weekdays = frozenset(
            _DAY_NAME_TO_WEEKDAY[str(d).strip().upper()[:3]] for d in raw_days
        )
        capacity_model = FTEBandCapacityModel.from_params(self.cfg.params.get("fte_bands"))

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

                planned = (
                    rec.planned_effort_target_rgs
                    if planned_scope == "target_rgs"
                    else rec.planned_effort_all_rgs
                )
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

                if planned <= Decimal("0"):
                    outcomes.append(
                        RuleOutcome(
                            rule_id=self.id,
                            wi_id=wi.wi_id,
                            bm_number=bm,
                            status=RuleStatus.NA,
                            severity=self.cfg.severity,
                            details={
                                "required_days": "0",
                                "available_days": "0",
                                "implied_fte": "0",
                            },
                        )
                    )
                    continue

                if w_start is None or w_end is None or w_end < w_start:
                    outcomes.append(
                        RuleOutcome(
                            rule_id=self.id,
                            wi_id=wi.wi_id,
                            bm_number=bm,
                            status=RuleStatus.FAIL,
                            severity=self.cfg.severity,
                            comment=f"{self.id}: invalid or missing MCR window on {bm}",
                        )
                    )
                    continue

                # Cap huge sentinel windows (e.g., year 2149) only after exact O(1) weekday math
                available_days = count_working_days(
                    w_start,
                    w_end,
                    working_weekdays=working_weekdays,
                    holidays=ctx.holidays,
                )

                cap = capacity_model.evaluate(
                    planned_hours=planned,
                    available_days=available_days,
                    hours_per_day=hours_per_day,
                )

                planned_fmt = f"{planned.normalize():,.3f}".rstrip("0").rstrip(".")
                window_str = f"{w_start.strftime('%d.%m.%Y')}-{w_end.strftime('%d.%m.%Y')}"
                msg = (
                    f"{self.id}: {planned_fmt} h needs {cap.required_days} working days at "
                    f"{hours_per_day} h/day; window {window_str} has {cap.available_days} days, "
                    f"implied {cap.implied_fte} FTE (limit {cap.max_allowed_fte}, "
                    f"illustrative figures) on {bm}"
                )
                details = {
                    "required_days": str(cap.required_days),
                    "available_days": str(cap.available_days),
                    "implied_fte": str(cap.implied_fte),
                }

                outcomes.append(
                    RuleOutcome(
                        rule_id=self.id,
                        wi_id=wi.wi_id,
                        bm_number=bm,
                        status=RuleStatus.FAIL if cap.exceeds_limit else RuleStatus.PASS,
                        severity=self.cfg.severity,
                        comment=msg if cap.exceeds_limit else "",
                        details=details,
                    )
                )

        return outcomes
