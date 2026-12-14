"""Unit and property tests for rules R1-R5b and CapacityModel."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from billability.config.loader import load_ruleset
from billability.domain.models import BMRecord, RuleStatus, WorkItem
from billability.rules import (
    BMHasResourceGroupRule,
    BMPresentRule,
    EffortFitsWindowRule,
    EvaluationContext,
    MCREndRunwayRule,
    MCRStatusInRule,
    PlannedExceedsRQ1Rule,
)
from billability.rules.r5b_effort_window import count_working_days


def _default_cfg():
    return load_ruleset(Path("config/default_ruleset.yaml"))


def test_r1_bm_present_and_bc_exempt() -> None:
    cfg = _default_cfg()
    r1_cfg = next(r for r in cfg.rules if r.id == "R1")
    rule = BMPresentRule(r1_cfg)

    wis = (
        WorkItem(
            wi_id="RQONE00000001",
            wi_type="W",
            title="Valid",
            raw_bm_cell="BM-00101099_003",
            bm_numbers=("BM-00101099_003",),
        ),
        WorkItem(
            wi_id="RQONE00000002",
            wi_type="W",
            title="Missing",
            raw_bm_cell="",
            bm_numbers=(),
        ),
        WorkItem(
            wi_id="RQONE00000003",
            wi_type="BC",
            title="Container",
            raw_bm_cell="",
            bm_numbers=(),
        ),
        WorkItem(
            wi_id="RQONE00000004",
            wi_type="I-FD",
            title="Malformed",
            raw_bm_cell="BM-123",
            bm_numbers=(),
            malformed_bms=("BM-123",),
        ),
    )
    ctx = EvaluationContext(
        ruleset=cfg,
        work_items=wis,
        bm_records={},
        reference_date=date(2026, 12, 13),
    )
    outcomes = {o.wi_id: o for o in rule.evaluate(ctx)}
    assert outcomes["RQONE00000001"].status == RuleStatus.PASS
    assert outcomes["RQONE00000002"].status == RuleStatus.FAIL
    assert "BM Number missing" in outcomes["RQONE00000002"].comment
    assert outcomes["RQONE00000003"].status == RuleStatus.NA
    assert outcomes["RQONE00000004"].status == RuleStatus.FAIL
    assert "malformed BM value" in outcomes["RQONE00000004"].comment


def test_r2_any_vs_all_mode() -> None:
    cfg = _default_cfg()
    r2_cfg = next(r for r in cfg.rules if r.id == "R2")
    wi = WorkItem(
        wi_id="RQONE00000001",
        wi_type="W",
        title="Task",
        raw_bm_cell="BM-00101099_003",
        bm_numbers=("BM-00101099_003",),
    )
    bm_rec = BMRecord(
        bm_number="BM-00101099_003",
        resource_groups=frozenset({"1040205", "9999999"}),
    )
    ctx = EvaluationContext(
        ruleset=cfg,
        work_items=(wi,),
        bm_records={"BM-00101099_003": bm_rec},
        reference_date=date(2026, 12, 13),
    )
    assert BMHasResourceGroupRule(r2_cfg).evaluate(ctx)[0].status == RuleStatus.PASS

    r2_all_cfg = r2_cfg.model_copy(
        update={"params": {"rg_ref": "required_rg_ids", "match_mode": "all"}}
    )
    res_all = BMHasResourceGroupRule(r2_all_cfg).evaluate(ctx)[0]
    assert res_all.status == RuleStatus.FAIL
    assert "missing RG" in res_all.comment


def test_r3_status_inconsistent_and_disallowed() -> None:
    cfg = _default_cfg()
    r3_cfg = next(r for r in cfg.rules if r.id == "R3")
    wi = WorkItem(
        wi_id="RQONE00000001",
        wi_type="W",
        title="Task",
        raw_bm_cell="BM-00101099_003",
        bm_numbers=("BM-00101099_003",),
    )
    ctx_hold = EvaluationContext(
        ruleset=cfg,
        work_items=(wi,),
        bm_records={
            "BM-00101099_003": BMRecord(bm_number="BM-00101099_003", statuses=frozenset({"HOLD"}))
        },
        reference_date=date(2026, 12, 13),
    )
    res_hold = MCRStatusInRule(r3_cfg).evaluate(ctx_hold)[0]
    assert res_hold.status == RuleStatus.FAIL
    assert "HOLD" in res_hold.comment

    ctx_multi = EvaluationContext(
        ruleset=cfg,
        work_items=(wi,),
        bm_records={
            "BM-00101099_003": BMRecord(
                bm_number="BM-00101099_003", statuses=frozenset({"HOLD", "WORK"})
            )
        },
        reference_date=date(2026, 12, 13),
    )
    res_multi = MCRStatusInRule(r3_cfg).evaluate(ctx_multi)[0]
    assert res_multi.status == RuleStatus.FAIL
    assert "inconsistent statuses" in res_multi.comment


def test_r4_gt_vs_ge_and_multi_bm_and_blank() -> None:
    cfg = _default_cfg()
    r4_cfg = next(r for r in cfg.rules if r.id == "R4")
    wi_equal = WorkItem(
        wi_id="RQONE00000001",
        wi_type="W",
        title="Equal",
        raw_bm_cell="BM-00101099_003",
        bm_numbers=("BM-00101099_003",),
        rq1_effort=Decimal("100.000"),
    )
    bm_rec = BMRecord(
        bm_number="BM-00101099_003",
        planned_effort_target_rgs=Decimal("100.000"),
    )
    ctx = EvaluationContext(
        ruleset=cfg,
        work_items=(wi_equal,),
        bm_records={"BM-00101099_003": bm_rec},
        reference_date=date(2026, 12, 13),
        bm_demand_sums={"BM-00101099_003": Decimal("100.000")},
        bm_wi_counts={"BM-00101099_003": 1},
    )
    assert PlannedExceedsRQ1Rule(r4_cfg).evaluate(ctx)[0].status == RuleStatus.FAIL

    r4_ge = r4_cfg.model_copy(update={"params": {**r4_cfg.params, "comparison": "ge"}})
    assert PlannedExceedsRQ1Rule(r4_ge).evaluate(ctx)[0].status == RuleStatus.PASS

    wi_blank = WorkItem(
        wi_id="RQONE00000002",
        wi_type="W",
        title="Blank effort",
        raw_bm_cell="BM-00101099_003",
        bm_numbers=("BM-00101099_003",),
        rq1_effort=None,
    )
    ctx_blank = EvaluationContext(
        ruleset=cfg,
        work_items=(wi_blank,),
        bm_records={"BM-00101099_003": bm_rec},
        reference_date=date(2026, 12, 13),
    )
    out_blank = PlannedExceedsRQ1Rule(r4_cfg).evaluate(ctx_blank)[0]
    assert out_blank.status == RuleStatus.NA
    assert any("RQ1 Effort empty" in w for w in out_blank.warnings)


def test_r5a_runway_boundaries_and_sentinel() -> None:
    cfg = _default_cfg()
    r5a_cfg = next(r for r in cfg.rules if r.id == "R5a")
    wi = WorkItem(
        wi_id="RQONE00000001",
        wi_type="W",
        title="Runway",
        raw_bm_cell="BM-00101099_003",
        bm_numbers=("BM-00101099_003",),
    )
    ref = date(2026, 12, 13)

    # Exactly 2 months -> PASS with warning (< 3 months)
    ctx_2m = EvaluationContext(
        ruleset=cfg,
        work_items=(wi,),
        bm_records={
            "BM-00101099_003": BMRecord(
                bm_number="BM-00101099_003",
                window_end_target_rgs=date(2027, 2, 13),
            )
        },
        reference_date=ref,
    )
    res_2m = MCREndRunwayRule(r5a_cfg).evaluate(ctx_2m)[0]
    assert res_2m.status == RuleStatus.PASS
    assert any("3-month runway" in w for w in res_2m.warnings)

    # 1 day below 2 months -> FAIL
    ctx_below = EvaluationContext(
        ruleset=cfg,
        work_items=(wi,),
        bm_records={
            "BM-00101099_003": BMRecord(
                bm_number="BM-00101099_003",
                window_end_target_rgs=date(2027, 2, 12),
            )
        },
        reference_date=ref,
    )
    assert MCREndRunwayRule(r5a_cfg).evaluate(ctx_below)[0].status == RuleStatus.FAIL

    # Sentinel 2149 -> PASS with sentinel warning
    ctx_sentinel = EvaluationContext(
        ruleset=cfg,
        work_items=(wi,),
        bm_records={
            "BM-00101099_003": BMRecord(
                bm_number="BM-00101099_003",
                window_end_target_rgs=date(2149, 12, 31),
            )
        },
        reference_date=ref,
    )
    res_sentinel = MCREndRunwayRule(r5a_cfg).evaluate(ctx_sentinel)[0]
    assert res_sentinel.status == RuleStatus.PASS
    assert any("sentinel" in w for w in res_sentinel.warnings)


def test_r5b_working_days_and_holidays() -> None:
    # Mon Dec 14 to Fri Dec 18, 2026 = 5 working days, minus 1 holiday = 4
    wd = count_working_days(
        date(2026, 12, 14),
        date(2026, 12, 18),
        working_weekdays=frozenset({0, 1, 2, 3, 4}),
        holidays=frozenset({date(2026, 12, 16)}),
    )
    assert wd == 4

    cfg = _default_cfg()
    r5b_cfg = next(r for r in cfg.rules if r.id == "R5b")
    wi = WorkItem(
        wi_id="RQONE00000001",
        wi_type="W",
        title="Capacity",
        raw_bm_cell="BM-00101099_003",
        bm_numbers=("BM-00101099_003",),
    )
    # 1 day window, 85 hours -> 10 required days / 1 available day = 10 FTE > limit 1 -> FAIL
    ctx = EvaluationContext(
        ruleset=cfg,
        work_items=(wi,),
        bm_records={
            "BM-00101099_003": BMRecord(
                bm_number="BM-00101099_003",
                planned_effort_target_rgs=Decimal("85.000"),
                window_start_target_rgs=date(2026, 12, 14),
                window_end_target_rgs=date(2026, 12, 14),
            )
        },
        reference_date=date(2026, 12, 13),
    )
    res = EffortFitsWindowRule(r5b_cfg).evaluate(ctx)[0]
    assert res.status == RuleStatus.FAIL
    assert "implied 10.0 FTE (limit 1" in res.comment


@given(
    wi_type=st.text(max_size=20),
    title=st.text(max_size=50),
    bm_text=st.text(max_size=30),
    effort=st.one_of(
        st.none(),
        st.decimals(
            min_value=-10000, max_value=100000, places=2, allow_nan=False, allow_infinity=False
        ),
    ),
)
def test_property_rules_never_crash_on_arbitrary_inputs(
    wi_type: str,
    title: str,
    bm_text: str,
    effort: Decimal | None,
) -> None:
    cfg = _default_cfg()
    wi = WorkItem(
        wi_id="RQONE99999999",
        wi_type=wi_type,
        title=title,
        raw_bm_cell=bm_text,
        bm_numbers=("BM-00101099_003",) if bm_text else (),
        rq1_effort=effort,
    )
    ctx = EvaluationContext(
        ruleset=cfg,
        work_items=(wi,),
        bm_records={
            "BM-00101099_003": BMRecord(
                bm_number="BM-00101099_003",
                resource_groups=frozenset({"1040205"}),
                statuses=frozenset({"WORK"}),
                planned_effort_target_rgs=Decimal("500"),
                window_start_target_rgs=date(2026, 10, 1),
                window_end_target_rgs=date(2027, 6, 30),
            )
        },
        reference_date=date(2026, 12, 13),
    )
    for r_cfg in cfg.rules:
        from billability.rules import create_rule

        outcomes = create_rule(r_cfg).evaluate(ctx)
        assert isinstance(outcomes, list)
