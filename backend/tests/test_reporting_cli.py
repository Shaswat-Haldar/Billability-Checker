"""Unit and integration tests for Excel reporting, sanitisation, and CLI."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import openpyxl
from tests.fixtures import generate_synthetic_workbooks

from billability.cli import main as cli_main
from billability.config.loader import load_ruleset
from billability.domain.models import DataQualityFinding, DataQualitySeverity, WorkItem
from billability.engine.pipeline import run_evaluation
from billability.reporting.excel_writer import write_excel_report
from billability.security.sanitiser import sanitize_excel_cell


def test_sanitize_excel_cell_neutralizes_formulas() -> None:
    assert sanitize_excel_cell("=CMD|' /C calc'!A0") == "'=CMD|' /C calc'!A0"
    assert sanitize_excel_cell("+1+1") == "'+1+1"
    assert sanitize_excel_cell("-1+1") == "'-1+1"
    assert sanitize_excel_cell("@SUM(A1:A2)") == "'@SUM(A1:A2)"
    assert sanitize_excel_cell("\t=1+1") == "'\t=1+1"
    assert sanitize_excel_cell("  =1+1") == "'  =1+1"
    assert sanitize_excel_cell("normal\x00text") == "normaltext"


def test_write_excel_report_sheets_and_sanitisation(tmp_path: Path) -> None:
    cfg = load_ruleset(Path("config/default_ruleset.yaml"))
    wi = WorkItem(
        wi_id="RQONE00000001",
        wi_type="W",
        title='=HYPERLINK("http://evil", "Click")',
        raw_bm_cell="BM-00101099_003",
        bm_numbers=("BM-00101099_003",),
        rq1_effort=Decimal("10"),
        assignee="Alice",
    )
    res = run_evaluation(
        ruleset=cfg,
        work_items=(wi,),
        bm_records={},
        reference_date=date(2026, 12, 13),
        rqo_filename="rqo.xlsx",
        rqo_sha256="a" * 64,
        mcr_filename="mcr.xlsx",
        mcr_sha256="b" * 64,
        data_quality_findings=(
            DataQualityFinding(
                code="TEST",
                severity=DataQualitySeverity.INFO,
                message="Synthetic finding",
            ),
        ),
    )
    out_xlsx = tmp_path / "report.xlsx"
    write_excel_report(res, cfg, out_xlsx)

    wb = openpyxl.load_workbook(out_xlsx)
    assert wb.sheetnames == ["Summary", "Work Items", "BM Rollup", "Data Quality", "Rules Applied"]
    ws_wi = wb["Work Items"]
    # Title is column 3, row 2
    title_val = ws_wi.cell(row=2, column=3).value
    assert isinstance(title_val, str)
    assert title_val.startswith("'=")


def test_cli_run_and_exit_codes(tmp_path: Path) -> None:
    rqo_path, mcr_path = generate_synthetic_workbooks(tmp_path)
    out_xlsx = tmp_path / "cli_report.xlsx"

    code_ok = cli_main(
        [
            "run",
            "--rqo",
            str(rqo_path),
            "--mcr",
            str(mcr_path),
            "--reference-date",
            "2026-12-13",
            "--out",
            str(out_xlsx),
        ]
    )
    assert code_ok == 0
    assert out_xlsx.is_file()

    # Synthetic fixtures have NOT OK items -> --fail-on-not-ok returns 1
    code_fail = cli_main(
        [
            "run",
            "--rqo",
            str(rqo_path),
            "--mcr",
            str(mcr_path),
            "--reference-date",
            "2026-12-13",
            "--out",
            str(out_xlsx),
            "--fail-on-not-ok",
        ]
    )
    assert code_fail == 1

    # Missing file returns 2
    code_err = cli_main(
        [
            "run",
            "--rqo",
            str(tmp_path / "missing.xlsx"),
            "--mcr",
            str(mcr_path),
            "--out",
            str(out_xlsx),
        ]
    )
    assert code_err == 2
