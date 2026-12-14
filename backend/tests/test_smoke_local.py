"""Local-only smoke test against the real sample files (skipped if not present)."""

from __future__ import annotations

from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from billability.config.loader import load_ruleset
from billability.domain.models import RuleStatus
from billability.engine.pipeline import run_evaluation
from billability.ingestion.readers import load_mcr_workbook, load_rqo_workbook

RQO_SAMPLE = Path("20261201T114305_RQONE00002454.xlsx")
MCR_SAMPLE = Path("MCR_PLAN_24092026.xlsx")


@pytest.mark.skipif(
    not (RQO_SAMPLE.is_file() and MCR_SAMPLE.is_file()),
    reason="Local sample files not present",
)
def test_real_sample_smoke_counts() -> None:
    cfg = load_ruleset(Path("config/default_ruleset.yaml"))

    rqo_res = load_rqo_workbook(RQO_SAMPLE, cfg.schema_mapping.rqo, bm_pattern=cfg.bm_pattern)
    assert len(rqo_res.sheets_read) == 9
    assert len(rqo_res.sheets_ignored) == 2
    assert len(rqo_res.work_items) == 173

    type_counts = Counter(wi.wi_type for wi in rqo_res.work_items)
    assert type_counts == {"W": 126, "I-FD": 18, "I-FD/IRM": 16, "BC": 13}

    blank_items = [wi for wi in rqo_res.work_items if not wi.raw_bm_cell]
    assert len(blank_items) == 42
    blank_by_type = Counter(wi.wi_type for wi in blank_items)
    assert blank_by_type == {"BC": 13, "W": 24, "I-FD": 4, "I-FD/IRM": 1}

    two_bm_cells = [wi for wi in rqo_res.work_items if len(wi.bm_numbers) == 2]
    assert len(two_bm_cells) == 9

    assert len(rqo_res.bm_set) == 84

    mcr_res = load_mcr_workbook(
        MCR_SAMPLE,
        cfg.schema_mapping.mcr,
        rqo_bm_set=rqo_res.bm_set,
        required_rg_ids=cfg.reference_data.required_rg_ids,
        reference_date=date(2026, 12, 13),
        stale_after_days=cfg.output.stale_after_days,
    )
    assert mcr_res.total_rows == 114_082
    assert mcr_res.distinct_mcr_ids == 12_463

    found_bms = set(mcr_res.bm_records.keys())
    assert len(found_bms) == 67
    assert len(rqo_res.bm_set - found_bms) == 17

    pairs = [(wi.wi_id, bm) for wi in rqo_res.work_items for bm in wi.bm_numbers]
    assert len(pairs) == 140
    matched_pairs = [p for p in pairs if p[1] in found_bms]
    unmatched_pairs = [p for p in pairs if p[1] not in found_bms]
    assert len(matched_pairs) == 120
    assert len(unmatched_pairs) == 20

    # Verify R1, R2, R3 rule counts against Section 12 expected values
    run_res = run_evaluation(
        ruleset=cfg,
        work_items=rqo_res.work_items,
        bm_records=mcr_res.bm_records,
        reference_date=date(2026, 12, 13),
        rqo_filename=RQO_SAMPLE.name,
        rqo_sha256="0" * 64,
        mcr_filename=MCR_SAMPLE.name,
        mcr_sha256="0" * 64,
        mcr_row_count=mcr_res.total_rows,
        mcr_distinct_ids=mcr_res.distinct_mcr_ids,
        data_quality_findings=rqo_res.findings + mcr_res.findings,
    )

    all_outcomes = [o for wv in run_res.wi_verdicts for o in wv.outcomes]
    r1_fails = [o for o in all_outcomes if o.rule_id == "R1" and o.status == RuleStatus.FAIL]
    r1_nas = [o for o in all_outcomes if o.rule_id == "R1" and o.status == RuleStatus.NA]
    assert len(r1_fails) == 29
    assert len(r1_nas) == 13

    r2_outcomes = [o for o in all_outcomes if o.rule_id == "R2"]
    r2_not_in_plan = [
        o
        for o in r2_outcomes
        if o.status == RuleStatus.FAIL and "not found in MCR plan" in o.comment
    ]
    r2_no_rg = [
        o for o in r2_outcomes if o.status == RuleStatus.FAIL and "has none of RG" in o.comment
    ]
    r2_pass = [o for o in r2_outcomes if o.status == RuleStatus.PASS]
    assert len(r2_not_in_plan) == 20
    assert len(r2_no_rg) == 23
    assert len(r2_pass) == 97

    # R3 on matched pairs (120 matched pairs): 116 WORK, 4 other (2 HOLD, 1 WISH, 1 RESV)
    matched_bms = found_bms
    work_pairs = [p for p in matched_pairs if mcr_res.bm_records[p[1]].statuses == {"WORK"}]
    other_pairs = [p for p in matched_pairs if mcr_res.bm_records[p[1]].statuses != {"WORK"}]
    assert len(work_pairs) == 116
    assert len(other_pairs) == 4
    other_statuses = Counter(next(iter(mcr_res.bm_records[p[1]].statuses)) for p in other_pairs)
    assert other_statuses == {"HOLD": 2, "WISH": 1, "RESV": 1}
    assert matched_bms  # non-empty
