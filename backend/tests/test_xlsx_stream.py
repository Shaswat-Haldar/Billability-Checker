"""Tests for low-memory chunked .xlsx streaming and MCR streaming equivalence."""

from __future__ import annotations

import tracemalloc
from datetime import date, datetime
from pathlib import Path

import pytest
import xlsxwriter
from hypothesis import given, settings
from hypothesis import strategies as st
from python_calamine import CalamineWorkbook

from billability.config.schema import MCRSchemaMapping
from billability.domain.exceptions import DataValidationError
from billability.ingestion import readers
from billability.ingestion.normalisers import normalize_text
from billability.ingestion.readers import _cell_to_str, load_mcr_workbook
from billability.ingestion.xlsx_stream import (
    StreamingUnsupportedError,
    col_letters_to_index,
    list_sheet_names,
    stream_columns,
)


def _norm(s: str) -> str:
    return normalize_text(s).casefold()


def _build_synthetic_workbook(path: Path, *, constant_memory: bool) -> None:
    wb = xlsxwriter.Workbook(str(path), {"constant_memory": constant_memory})
    fmt_dmy = wb.add_format({"num_format": "dd.mm.yyyy"})
    fmt_iso = wb.add_format({"num_format": "yyyy-mm-dd"})
    fmt_dt = wb.add_format({"num_format": "yyyy-mm-dd hh:mm:ss"})

    ws = wb.add_worksheet("Sheet1")
    headers = ["  MCR ID ", "Noise1", "Text", "NumID", "DateDMY", "DateISO", "DT", "Bool", "Form"]
    for c, h in enumerate(headers):
        ws.write(0, c, h)

    # Row 1: special chars, leading/trailing spaces, numeric ID, dates, bool, formula
    ws.write(1, 0, "BM-20260101_001")
    ws.write(1, 1, "ignored")
    ws.write(1, 2, "  A & B < C > D  ")
    ws.write(1, 3, 1040205)
    ws.write_datetime(1, 4, datetime(2026, 9, 24), fmt_dmy)
    ws.write_datetime(1, 5, datetime(2026, 10, 15), fmt_iso)
    ws.write_datetime(1, 6, datetime(2026, 9, 24, 14, 30, 0), fmt_dt)
    ws.write_boolean(1, 7, True)
    ws.write_formula(1, 8, "=1+1", None, 2)

    # Row 2: empty cells & float
    ws.write(2, 0, "BM-20260101_002")
    ws.write(2, 3, 12.5)
    ws.write_boolean(2, 7, False)
    ws.write_formula(2, 8, '="hello"', None, "hello")

    ws2 = wb.add_worksheet("SecondSheet")
    ws2.write(0, 0, "ColA")
    ws2.write(1, 0, "val")
    wb.close()


@pytest.mark.parametrize("constant_memory", [False, True])
def test_stream_matches_calamine_cell_for_cell(tmp_path: Path, constant_memory: bool) -> None:
    xlsx_path = tmp_path / f"synth_{constant_memory}.xlsx"
    _build_synthetic_workbook(xlsx_path, constant_memory=constant_memory)

    wanted = ["MCR ID", "Text", "NumID", "DateDMY", "DateISO", "DT", "Bool", "Form"]
    missing, row_iter = stream_columns(str(xlsx_path), "Sheet1", wanted, normalise_header=_norm)
    assert missing == []
    streamed_rows = [[_cell_to_str(v) for v in row] for row in row_iter]

    cal_rows = (
        CalamineWorkbook.from_path(xlsx_path)
        .get_sheet_by_name("Sheet1")
        .to_python(skip_empty_area=False)
    )
    cal_indices = [0, 2, 3, 4, 5, 6, 7, 8]
    expected_rows = [
        [_cell_to_str(r[i]) if i < len(r) else "" for i in cal_indices] for r in cal_rows[1:]
    ]
    assert streamed_rows == expected_rows


def test_sheet_names_col_letters_and_missing_headers(tmp_path: Path) -> None:
    xlsx_path = tmp_path / "meta.xlsx"
    _build_synthetic_workbook(xlsx_path, constant_memory=False)

    assert list_sheet_names(str(xlsx_path)) == ["Sheet1", "SecondSheet"]
    assert col_letters_to_index("A") == 0
    assert col_letters_to_index("Z") == 25
    assert col_letters_to_index("AA") == 26
    assert col_letters_to_index("AZ") == 51

    missing, row_iter = stream_columns(
        str(xlsx_path),
        "Sheet1",
        ["mcr id", "DoesNotExist"],
        normalise_header=_norm,
    )
    assert missing == ["DoesNotExist"]
    assert list(row_iter) == []

    with pytest.raises(StreamingUnsupportedError):
        list_sheet_names(str(tmp_path / "missing.xlsx"))


def test_row_limit_and_missing_column_error_unchanged(tmp_path: Path) -> None:
    xlsx_path = tmp_path / "mcr.xlsx"
    wb = xlsxwriter.Workbook(str(xlsx_path))
    ws = wb.add_worksheet("Sheet1")
    headers = [
        "MCR ID",
        "Resource Group ID",
        "MCR ID Status",
        "Planned Efforts",
        "MCR Start Date",
        "MCR End Date",
        "Record Date",
        "Unit of Measure",
    ]
    for c, h in enumerate(headers):
        ws.write(0, c, h)
    for r in range(1, 6):
        ws.write(r, 0, f"BM-20260101_00{r}")
        ws.write(r, 1, "RG1")
        ws.write(r, 2, "Approved")
        ws.write(r, 3, 10.0)
        ws.write(r, 4, "2026-01-01")
        ws.write(r, 5, "2026-12-31")
        ws.write(r, 6, "2026-09-24")
        ws.write(r, 7, "H")
    wb.close()

    mapping = MCRSchemaMapping()
    with pytest.raises(DataValidationError, match="exceeding maximum"):
        load_mcr_workbook(
            xlsx_path,
            mapping,
            rqo_bm_set=frozenset({"BM-20260101_001"}),
            required_rg_ids=["RG1"],
            reference_date=date(2026, 9, 25),
            max_rows=3,
        )

    bad_path = tmp_path / "bad_mcr.xlsx"
    wb2 = xlsxwriter.Workbook(str(bad_path))
    ws2 = wb2.add_worksheet("Sheet1")
    ws2.write(0, 0, "MCR ID")
    ws2.write(0, 1, "ExtraNoise")
    ws2.write(1, 0, "BM-20260101_001")
    wb2.close()

    with pytest.raises(DataValidationError) as exc_info:
        load_mcr_workbook(
            bad_path,
            mapping,
            rqo_bm_set=frozenset({"BM-20260101_001"}),
            required_rg_ids=["RG1"],
            reference_date=date(2026, 9, 25),
        )
    assert "missing required columns" in str(exc_info.value)
    assert "ExtraNoise" in exc_info.value.unexpected_columns


def test_load_mcr_streaming_equals_legacy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    xlsx_path = tmp_path / "mcr_eq.xlsx"
    wb = xlsxwriter.Workbook(str(xlsx_path))
    fmt_d = wb.add_format({"num_format": "dd.mm.yyyy"})
    ws = wb.add_worksheet("Sheet1")
    headers = [
        "MCR ID",
        "Resource Group ID",
        "MCR ID Status",
        "Planned Efforts",
        "MCR Start Date",
        "MCR End Date",
        "Record Date",
        "Unit of Measure",
    ]
    for c, h in enumerate(headers):
        ws.write(0, c, h)

    rows = [
        (
            "BM-20260101_001",
            "RG-A",
            "Approved",
            12.5,
            datetime(2026, 1, 1),
            datetime(2026, 12, 31),
            datetime(2026, 9, 24),
            "H",
        ),
        (
            "BM-20260101_001",
            "RG-B",
            "Approved",
            5.0,
            datetime(2026, 2, 1),
            datetime(2026, 11, 30),
            datetime(2026, 9, 24),
            "H",
        ),
        (
            "BM-20260101_002",
            "RG-A",
            "Closed",
            0.0,
            datetime(2026, 1, 1),
            datetime(2026, 6, 30),
            datetime(2026, 9, 24),
            "DAY",
        ),
        (
            "BM-99999999_999",
            "RG-A",
            "Approved",
            99.0,
            datetime(2026, 1, 1),
            datetime(2026, 12, 31),
            datetime(2026, 9, 24),
            "H",
        ),
    ]
    for r_idx, row in enumerate(rows, start=1):
        ws.write(r_idx, 0, row[0])
        ws.write(r_idx, 1, row[1])
        ws.write(r_idx, 2, row[2])
        ws.write(r_idx, 3, row[3])
        ws.write_datetime(r_idx, 4, row[4], fmt_d)
        ws.write_datetime(r_idx, 5, row[5], fmt_d)
        ws.write_datetime(r_idx, 6, row[6], fmt_d)
        ws.write(r_idx, 7, row[7])
    wb.close()

    mapping = MCRSchemaMapping()
    rqo_bms = frozenset({"BM-20260101_001", "BM-20260101_002"})
    streamed = load_mcr_workbook(
        xlsx_path,
        mapping,
        rqo_bm_set=rqo_bms,
        required_rg_ids=["RG-A"],
        reference_date=date(2026, 12, 1),
    )
    assert streamed.bm_records

    monkeypatch.setattr(readers, "_scan_mcr_streaming", lambda *a, **kw: None)
    legacy = load_mcr_workbook(
        xlsx_path,
        mapping,
        rqo_bm_set=rqo_bms,
        required_rg_ids=["RG-A"],
        reference_date=date(2026, 12, 1),
    )

    assert streamed.bm_records == legacy.bm_records
    assert streamed.total_rows == legacy.total_rows
    assert streamed.distinct_mcr_ids == legacy.distinct_mcr_ids
    assert streamed.record_dates == legacy.record_dates
    assert [(f.code, f.message) for f in streamed.findings] == [
        (f.code, f.message) for f in legacy.findings
    ]


def test_stream_30k_rows_under_25_mib(tmp_path: Path) -> None:
    xlsx_path = tmp_path / "large_30k.xlsx"
    wb = xlsxwriter.Workbook(str(xlsx_path), {"constant_memory": True})
    ws = wb.add_worksheet("Sheet1")
    ws.write(0, 0, "MCR ID")
    ws.write(0, 1, "Effort")
    for r in range(1, 30_001):
        ws.write(r, 0, f"BM-20260101_{r:03d}")
        ws.write(r, 1, r * 0.5)
    wb.close()

    tracemalloc.start()
    try:
        missing, row_iter = stream_columns(
            str(xlsx_path), "Sheet1", ["MCR ID", "Effort"], normalise_header=_norm
        )
        assert missing == []
        count = sum(1 for _ in row_iter)
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert count == 30_000
    assert peak_bytes < 25 * 1024 * 1024


@given(
    rows=st.lists(
        st.tuples(
            st.one_of(
                st.none(),
                st.integers(min_value=-100000, max_value=100000),
                st.floats(
                    min_value=-1000.0, max_value=1000.0, allow_nan=False, allow_infinity=False
                ),
                st.text(
                    alphabet=st.characters(
                        blacklist_categories=("Cs", "Cc"),
                        blacklist_characters="\r\n",
                    ),
                    max_size=20,
                ),
                st.booleans(),
            ),
            st.one_of(
                st.none(),
                st.dates(min_value=date(1990, 1, 1), max_value=date(2040, 12, 31)),
            ),
        ),
        min_size=1,
        max_size=15,
    )
)
@settings(max_examples=20, deadline=None)
def test_hypothesis_stream_matches_calamine(
    tmp_path_factory: pytest.TempPathFactory,
    rows: list[tuple[object, date | None]],
) -> None:
    xlsx_path = tmp_path_factory.mktemp("hyp") / "rand.xlsx"
    wb = xlsxwriter.Workbook(str(xlsx_path))
    fmt_d = wb.add_format({"num_format": "yyyy-mm-dd"})
    ws = wb.add_worksheet("Sheet1")
    ws.write(0, 0, "ColA")
    ws.write(0, 1, "ColB")
    for r_idx, (val_a, val_b) in enumerate(rows, start=1):
        if isinstance(val_a, bool):
            ws.write_boolean(r_idx, 0, val_a)
        elif isinstance(val_a, (int, float)):
            ws.write_number(r_idx, 0, val_a)
        elif isinstance(val_a, str):
            ws.write_string(r_idx, 0, val_a)
        if val_b is not None:
            ws.write_datetime(r_idx, 1, datetime(val_b.year, val_b.month, val_b.day), fmt_d)
    wb.close()

    missing, row_iter = stream_columns(
        str(xlsx_path), "Sheet1", ["ColA", "ColB"], normalise_header=_norm
    )
    assert missing == []
    streamed = [[_cell_to_str(v) for v in r] for r in row_iter]

    cal_rows = (
        CalamineWorkbook.from_path(xlsx_path)
        .get_sheet_by_name("Sheet1")
        .to_python(skip_empty_area=False)
    )
    legacy = [[_cell_to_str(r[i]) if i < len(r) else "" for i in (0, 1)] for r in cal_rows[1:]]
    assert streamed == legacy
