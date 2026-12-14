"""R1: BM Number present and well-formed on applicable work item types."""

from __future__ import annotations

from billability.domain.models import RuleOutcome, RuleStatus
from billability.rules.base import EvaluationContext, Rule
from billability.rules.registry import register_rule


@register_rule
class BMPresentRule(Rule):
    """Checks that applicable work items carry at least one valid, non-malformed BM Number."""

    rule_type = "bm_present"

    def evaluate(self, ctx: EvaluationContext) -> list[RuleOutcome]:
        applies_to = {str(t).strip() for t in self.cfg.params.get("applies_to_types", [])}
        outcomes: list[RuleOutcome] = []

        for wi in ctx.work_items:
            if applies_to and wi.wi_type not in applies_to:
                outcomes.append(
                    RuleOutcome(
                        rule_id=self.id,
                        wi_id=wi.wi_id,
                        bm_number=None,
                        status=RuleStatus.NA,
                        severity=self.cfg.severity,
                    )
                )
                continue

            if wi.malformed_bms:
                malformed_str = ", ".join(f"'{tok}'" for tok in wi.malformed_bms)
                outcomes.append(
                    RuleOutcome(
                        rule_id=self.id,
                        wi_id=wi.wi_id,
                        bm_number=None,
                        status=RuleStatus.FAIL,
                        severity=self.cfg.severity,
                        comment=f"{self.id}: malformed BM value {malformed_str}",
                    )
                )
                continue

            if not wi.bm_numbers:
                outcomes.append(
                    RuleOutcome(
                        rule_id=self.id,
                        wi_id=wi.wi_id,
                        bm_number=None,
                        status=RuleStatus.FAIL,
                        severity=self.cfg.severity,
                        comment=f"{self.id}: BM Number missing (Type {wi.wi_type})",
                    )
                )
                continue

            outcomes.append(
                RuleOutcome(
                    rule_id=self.id,
                    wi_id=wi.wi_id,
                    bm_number=None,
                    status=RuleStatus.PASS,
                    severity=self.cfg.severity,
                )
            )

        return outcomes
