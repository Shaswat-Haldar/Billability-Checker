"""Unit tests for normalisers and Excel ingestion."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from tests.fixtures import generate_synthetic_workbooks

from billability.config.loader import load_ruleset
from billability.domain.exceptions import DataValidationError
from billability.ingestion.normalisers import parse_bm_cell, parse_date, parse_decimal
from billability.ingestion.readers import load_mcr_workbook, load_rqo_workbook


def test_parse_bm_cell_quirks() -> None:
    valid, malformed, _ = parse_bm_cell("  bm-00101099_003\u00a0\u200b BM-00101099_006  ")
    assert valid == ("BM-00101099_003", "BM-00101099_006")
    assert malformed == ()

    valid2, malformed2, _ = parse_bm_cell("BM-123 BM-00101099_003")
    assert valid2 == ("BM-00101099_003",)
    assert malformed2 == ("BM-123",)


def test_parse_decimal_and_date() -> None:
    assert parse_decimal("1,234.5678") == (Decimal("1234.568"), False)
    assert parse_decimal(None) == (None, False)
    assert parse_decimal("abc") == (None, True)

    assert parse_date("24.09.2026") == (date(2026, 9, 24), False)
    assert parse_date("2026-09-24 00:00:00") == (date(2026, 9, 24), False)
    assert parse_date("not-a-date") == (None, True)


def test_load_synthetic_workbooks(tmp_path: Path) -> None:
    cfg = load_ruleset(Path("config/default_ruleset.yaml"))
    rqo_path, mcr_path = generate_synthetic_workbooks(tmp_path)

    rqo_res = load_rqo_workbook(rqo_path, cfg.schema_mapping.rqo, bm_pattern=cfg.bm_pattern)
    assert rqo_res.sheets_read == ("Inbox", "CaS")
    assert set(rqo_res.sheets_ignored) == {"Team_Availability", "Load_Curve"}
    assert len(rqo_res.work_items) == 5  # 1 duplicate dropped
    assert any(f.code == "RQO_DUPLICATE_WI_ID" for f in rqo_res.findings)
    assert any(f.code == "RQO_MALFORMED_BM" for f in rqo_res.findings)

    mcr_res = load_mcr_workbook(
        mcr_path,
        cfg.schema_mapping.mcr,
        rqo_bm_set=rqo_res.bm_set,
        required_rg_ids=cfg.reference_data.required_rg_ids,
        reference_date=date(2026, 12, 13),
        stale_after_days=cfg.output.stale_after_days,
    )
    assert mcr_res.total_rows == 2
    assert "BM-00101099_003" in mcr_res.bm_records
    rec = mcr_res.bm_records["BM-00101099_003"]
    assert "1040205" in rec.resource_groups
    assert rec.planned_effort_target_rgs == Decimal("500.000")
    assert any(f.code == "MCR_SNAPSHOT_STALE" for f in mcr_res.findings)


def test_missing_columns_raises_data_validation_error(tmp_path: Path) -> None:
    import openpyxl

    bad_mcr = tmp_path / "bad_mcr.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(["Wrong Col 1", "Wrong Col 2"])
    ws.append(["a", "b"])
    wb.save(bad_mcr)

    cfg = load_ruleset(Path("config/default_ruleset.yaml"))
    with pytest.raises(DataValidationError) as exc_info:
        load_mcr_workbook(
            bad_mcr,
            cfg.schema_mapping.mcr,
            rqo_bm_set=frozenset(),
            required_rg_ids=[],
            reference_date=date(2026, 12, 13),
        )
    assert "MCR ID" in exc_info.value.missing_columns
