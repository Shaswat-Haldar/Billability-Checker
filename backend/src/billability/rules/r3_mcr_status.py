"""R3: MCR ID Status is in allowed statuses (default WORK)."""

from __future__ import annotations

from billability.domain.models import RuleOutcome, RuleStatus
from billability.rules.base import EvaluationContext, Rule
from billability.rules.registry import register_rule


@register_rule
class MCRStatusInRule(Rule):
    """Checks that each BM Number's MCR ID Status is in the configured allowed list."""

    rule_type = "mcr_status_in"

    def evaluate(self, ctx: EvaluationContext) -> list[RuleOutcome]:
        allowed = [str(s).strip().upper() for s in self.cfg.params.get("allowed", ["WORK"])]
        allowed_set = set(allowed)
        expected_label = "/".join(allowed)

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
                            status=RuleStatus.SKIPPED,
                            severity=self.cfg.severity,
                        )
                    )
                    continue

                statuses = sorted(bm_rec.statuses)
                status_str = ", ".join(statuses) if statuses else "missing"

                if len(statuses) > 1:
                    outcomes.append(
                        RuleOutcome(
                            rule_id=self.id,
                            wi_id=wi.wi_id,
                            bm_number=bm,
                            status=RuleStatus.FAIL,
                            severity=self.cfg.severity,
                            comment=(
                                f"{self.id}: inconsistent statuses ({status_str}) on {bm} "
                                f"(expected {expected_label})"
                            ),
                            details={"mcr_status": status_str},
                        )
                    )
                elif len(statuses) == 0 or statuses[0] not in allowed_set:
                    outcomes.append(
                        RuleOutcome(
                            rule_id=self.id,
                            wi_id=wi.wi_id,
                            bm_number=bm,
                            status=RuleStatus.FAIL,
                            severity=self.cfg.severity,
                            comment=(
                                f"{self.id}: MCR status is {status_str} on {bm} "
                                f"(expected {expected_label})"
                            ),
                            details={"mcr_status": status_str},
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
                            details={"mcr_status": status_str},
                        )
                    )

        return outcomes
