"""CLI entrypoint for running billability checks headlessly."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from billability.config.loader import load_ruleset
from billability.config.schema import AppSettings
from billability.domain.exceptions import BillabilityError
from billability.engine.pipeline import load_holidays_csv, run_evaluation
from billability.ingestion.readers import load_mcr_workbook, load_rqo_workbook
from billability.reporting.excel_writer import write_excel_report
from billability.security.file_checks import compute_sha256, validate_upload_file
from billability.security.logging_filter import configure_logging


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="python -m billability",
        description="Billability Checker (BM Number Validation Tool)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run_cmd = sub.add_parser("run", help="Run billability check on RQO and MCR Excel files")
    run_cmd.add_argument("--rqo", type=Path, required=True, help="Path to RQO export (.xlsx/.xls)")
    run_cmd.add_argument("--mcr", type=Path, required=True, help="Path to MCR plan (.xlsx/.xls)")
    run_cmd.add_argument(
        "--ruleset",
        type=Path,
        default=Path("config/default_ruleset.yaml"),
        help="Path to ruleset YAML (default: config/default_ruleset.yaml)",
    )
    run_cmd.add_argument(
        "--reference-date",
        type=date.fromisoformat,
        default=date.today(),
        help="Reference date YYYY-MM-DD (default: today)",
    )
    run_cmd.add_argument(
        "--holidays",
        type=Path,
        default=None,
        help="Optional CSV file of holidays (column 'date')",
    )
    run_cmd.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Output Excel report path",
    )
    run_cmd.add_argument(
        "--fail-on-not-ok",
        action="store_true",
        help="Exit with code 1 if any work item is NOT OK",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the CLI and return an exit code."""
    configure_logging()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command != "run":
        parser.print_help()
        return 2

    settings = AppSettings()
    try:
        ruleset = load_ruleset(args.ruleset)
        validate_upload_file(
            args.rqo,
            label="RQO",
            max_bytes=settings.max_upload_bytes,
            max_uncompressed_bytes=settings.max_uncompressed_bytes,
            max_compression_ratio=settings.max_compression_ratio,
        )
        validate_upload_file(
            args.mcr,
            label="MCR",
            max_bytes=settings.max_upload_bytes,
            max_uncompressed_bytes=settings.max_uncompressed_bytes,
            max_compression_ratio=settings.max_compression_ratio,
        )

        rqo_sha = compute_sha256(args.rqo)
        mcr_sha = compute_sha256(args.mcr)

        rqo_res = load_rqo_workbook(
            args.rqo,
            ruleset.schema_mapping.rqo,
            bm_pattern=ruleset.bm_pattern,
            max_rows=settings.max_rows,
        )
        mcr_res = load_mcr_workbook(
            args.mcr,
            ruleset.schema_mapping.mcr,
            rqo_bm_set=rqo_res.bm_set,
            required_rg_ids=ruleset.reference_data.required_rg_ids,
            reference_date=args.reference_date,
            stale_after_days=ruleset.output.stale_after_days,
            max_rows=settings.max_rows,
        )
        holidays = load_holidays_csv(args.holidays)
        run_result = run_evaluation(
            ruleset=ruleset,
            work_items=rqo_res.work_items,
            bm_records=mcr_res.bm_records,
            reference_date=args.reference_date,
            rqo_filename=args.rqo.name,
            rqo_sha256=rqo_sha,
            mcr_filename=args.mcr.name,
            mcr_sha256=mcr_sha,
            mcr_row_count=mcr_res.total_rows,
            mcr_distinct_ids=mcr_res.distinct_mcr_ids,
            data_quality_findings=rqo_res.findings + mcr_res.findings,
            holidays=holidays,
        )
        write_excel_report(run_result, ruleset, args.out)
    except BillabilityError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    meta = run_result.metadata
    print(
        f"Run {meta.run_id}: total={meta.total_wis}, OK={meta.ok_count}, "
        f"NOT OK={meta.not_ok_count}, warnings={meta.warning_wi_count}, "
        f"DQ={meta.dq_issue_count}. Report: {args.out}"
    )
    if args.fail_on_not_ok and meta.not_ok_count > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
