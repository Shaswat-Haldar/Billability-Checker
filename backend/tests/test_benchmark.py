"""Performance benchmark test (114k+ MCR rows under 10 seconds)."""

from __future__ import annotations

import time
from datetime import date
from pathlib import Path

import pytest

from billability.config.loader import load_ruleset
from billability.engine.pipeline import run_evaluation
from billability.ingestion.readers import load_mcr_workbook, load_rqo_workbook

RQO_SAMPLE = Path("20261201T114305_RQONE00002454.xlsx")
MCR_SAMPLE = Path("MCR_PLAN_24092026.xlsx")


@pytest.mark.skipif(
    not (RQO_SAMPLE.is_file() and MCR_SAMPLE.is_file()),
    reason="Local sample files not present",
)
def test_benchmark_full_sample_under_10_seconds() -> None:
    cfg = load_ruleset(Path("config/default_ruleset.yaml"))
    t0 = time.perf_counter()
    rqo_res = load_rqo_workbook(RQO_SAMPLE, cfg.schema_mapping.rqo, bm_pattern=cfg.bm_pattern)
    mcr_res = load_mcr_workbook(
        MCR_SAMPLE,
        cfg.schema_mapping.mcr,
        rqo_bm_set=rqo_res.bm_set,
        required_rg_ids=cfg.reference_data.required_rg_ids,
        reference_date=date(2026, 12, 13),
        stale_after_days=cfg.output.stale_after_days,
    )
    res = run_evaluation(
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
    )
    elapsed = time.perf_counter() - t0
    assert res.metadata.total_wis == 173
    assert elapsed < 10.0, f"Full sample run took {elapsed:.2f}s (limit 10.0s)"
