"""Unit tests for the evaluation engine pipeline, dependency gating, and roll-up."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from billability.config.loader import load_ruleset
from billability.domain.models import BMRecord, RuleStatus, Verdict, WorkItem
from billability.engine.pipeline import run_evaluation
from billability.rules.base import EvaluationContext, Rule
from billability.rules.registry import register_rule


def test_engine_end_to_end_and_dependency_skip() -> None:
    cfg = load_ruleset(Path("config/default_ruleset.yaml"))
    wis = (
        WorkItem(
            wi_id="RQONE00000001",
            wi_type="W",
            title="Good WI",
            raw_bm_cell="BM-00101099_003",
            bm_numbers=("BM-00101099_003",),
            rq1_effort=Decimal("100"),
        ),
        WorkItem(
            wi_id="RQONE00000002",
            wi_type="W",
            title="Missing BM",
            raw_bm_cell="",
            bm_numbers=(),
            rq1_effort=Decimal("50"),
        ),
        WorkItem(
            wi_id="RQONE00000003",
            wi_type="BC",
            title="Exempt BC",
            raw_bm_cell="",
            bm_numbers=(),
        ),
    )
    bm_records = {
        "BM-00101099_003": BMRecord(
            bm_number="BM-00101099_003",
            resource_groups=frozenset({"1040205"}),
            statuses=frozenset({"WORK"}),
            planned_effort_target_rgs=Decimal("500"),
            window_start_target_rgs=date(2026, 10, 1),
            window_end_target_rgs=date(2027, 6, 30),
        )
    }

    res = run_evaluation(
        ruleset=cfg,
        work_items=wis,
        bm_records=bm_records,
        reference_date=date(2026, 12, 13),
        rqo_filename="rqo.xlsx",
        rqo_sha256="a" * 64,
        mcr_filename="mcr.xlsx",
        mcr_sha256="b" * 64,
    )
    assert res.metadata.total_wis == 3
    assert res.metadata.ok_count == 2
    assert res.metadata.not_ok_count == 1

    by_id = {wv.work_item.wi_id: wv for wv in res.wi_verdicts}
    assert by_id["RQONE00000001"].verdict == Verdict.OK
    assert by_id["RQONE00000002"].verdict == Verdict.NOT_OK
    assert by_id["RQONE00000002"].failed_rules == ("R1",)
    assert by_id["RQONE00000003"].verdict == Verdict.OK

    assert len(res.bm_verdicts) == 1
    assert res.bm_verdicts[0].verdict == Verdict.OK


def test_engine_isolates_crashing_rule() -> None:
    @register_rule
    class CrashingRule(Rule):
        rule_type = "_test_crashing_rule"

        def evaluate(self, ctx: EvaluationContext):  # type: ignore[override]
            raise RuntimeError("boom")

    cfg = load_ruleset(Path("config/default_ruleset.yaml"))
    crashing_cfg = cfg.model_copy(
        update={
            "rules": [
                cfg.rules[0],
                cfg.rules[0].model_copy(update={"id": "R_CRASH", "type": "_test_crashing_rule"}),
            ]
        }
    )
    wi = WorkItem(
        wi_id="RQONE00000001",
        wi_type="W",
        title="Task",
        raw_bm_cell="BM-00101099_003",
        bm_numbers=("BM-00101099_003",),
    )
    res = run_evaluation(
        ruleset=crashing_cfg,
        work_items=(wi,),
        bm_records={},
        reference_date=date(2026, 12, 13),
        rqo_filename="rqo.xlsx",
        rqo_sha256="a" * 64,
        mcr_filename="mcr.xlsx",
        mcr_sha256="b" * 64,
    )
    assert len(res.internal_errors) == 1
    assert res.wi_verdicts[0].verdict == Verdict.NOT_OK
    assert any(o.status == RuleStatus.ERROR for o in res.wi_verdicts[0].outcomes)
