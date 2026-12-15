"""Sanitised multi-sheet Excel report writer using xlsxwriter."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import xlsxwriter

from billability.config.schema import RulesetConfig
from billability.domain.models import RuleStatus, RunResult, Verdict, WIVerdict
from billability.security.sanitiser import sanitize_excel_cell


def _status_for_rule(wv: WIVerdict, rule_id: str) -> str:
    """Aggregate a single WI's status for a given rule across its BM pairs."""
    matching = [o for o in wv.outcomes if o.rule_id == rule_id]
    if not matching:
        return RuleStatus.NA.value
    statuses = [o.status for o in matching]
    if RuleStatus.ERROR in statuses:
        return RuleStatus.ERROR.value
    if RuleStatus.FAIL in statuses:
        return RuleStatus.FAIL.value
    if any(o.warnings for o in matching) or RuleStatus.WARN in statuses:
        return RuleStatus.WARN.value
    if RuleStatus.PASS in statuses:
        return RuleStatus.PASS.value
    if RuleStatus.SKIPPED in statuses:
        return RuleStatus.SKIPPED.value
    return RuleStatus.NA.value


def _collect_detail(wv: WIVerdict, key: str) -> str:
    vals = [o.details[key] for o in wv.outcomes if o.details.get(key)]
    return "; ".join(dict.fromkeys(vals))


def write_excel_report(
    result: RunResult,
    ruleset: RulesetConfig,
    out_path: Path,
) -> Path:
    """Write the 5-sheet billability Excel report with formula-injection sanitisation."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb = xlsxwriter.Workbook(
        str(out_path),
        {"strings_to_formulas": False, "strings_to_urls": False, "constant_memory": True},
    )

    fmt_header = wb.add_format(
        {
            "bold": True,
            "bg_color": "#1F2937",
            "font_color": "#FFFFFF",
            "border": 1,
            "valign": "vcenter",
        }
    )
    fmt_wrap = wb.add_format({"text_wrap": True, "valign": "top"})
    fmt_plain = wb.add_format({"valign": "top"})
    fmt_ok = wb.add_format({"bg_color": "#DCFCE7", "font_color": "#166534", "bold": True})
    fmt_fail = wb.add_format({"bg_color": "#FEE2E2", "font_color": "#991B1B", "bold": True})
    fmt_warn = wb.add_format({"bg_color": "#FEF3C7", "font_color": "#92400E", "bold": True})
    fmt_muted = wb.add_format({"bg_color": "#F3F4F6", "font_color": "#4B5563"})

    def status_fmt(val: str) -> Any:
        if val in {Verdict.OK.value, RuleStatus.PASS.value}:
            return fmt_ok
        if val in {Verdict.NOT_OK.value, RuleStatus.FAIL.value, RuleStatus.ERROR.value}:
            return fmt_fail
        if val == RuleStatus.WARN.value:
            return fmt_warn
        return fmt_muted

    # 1. Summary sheet
    ws_sum = wb.add_worksheet("Summary")
    ws_sum.write_row(0, 0, ["Metric", "Value"], fmt_header)
    meta = result.metadata
    summary_rows: list[tuple[str, str | int]] = [
        ("Run ID", meta.run_id),
        ("Timestamp (UTC)", meta.timestamp_utc.isoformat()),
        ("Ruleset ID", meta.ruleset_id),
        ("Ruleset Version", meta.ruleset_version),
        ("Engine Version", meta.engine_version),
        ("Reference Date", meta.reference_date.isoformat()),
        ("User", meta.user),
        ("RQO File", meta.rqo_filename),
        ("RQO SHA-256", meta.rqo_sha256),
        ("MCR File", meta.mcr_filename),
        ("MCR SHA-256", meta.mcr_sha256),
        ("MCR Total Rows", meta.mcr_row_count),
        ("MCR Distinct IDs", meta.mcr_distinct_ids),
        ("Total Work Items", meta.total_wis),
        ("OK Work Items", meta.ok_count),
        ("NOT OK Work Items", meta.not_ok_count),
        ("Work Items with Warnings", meta.warning_wi_count),
        ("Data Quality Findings", meta.dq_issue_count),
    ]
    for r_idx, (k, v) in enumerate(summary_rows, start=1):
        ws_sum.write_string(r_idx, 0, sanitize_excel_cell(k), fmt_plain)
        if isinstance(v, int):
            ws_sum.write_number(r_idx, 1, v, fmt_plain)
        else:
            ws_sum.write_string(r_idx, 1, sanitize_excel_cell(v), fmt_plain)

    # Top failing rules table on Summary
    start_row = len(summary_rows) + 3
    ws_sum.write_row(start_row, 0, ["Rule ID", "Failing Work Items"], fmt_header)
    sorted_failures = sorted(result.rule_failure_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    for offset, (rule_id, cnt) in enumerate(sorted_failures, start=1):
        ws_sum.write_string(start_row + offset, 0, sanitize_excel_cell(rule_id), fmt_plain)
        ws_sum.write_number(start_row + offset, 1, cnt, fmt_plain)
    ws_sum.set_column(0, 0, 28)
    ws_sum.set_column(1, 1, 70)
    ws_sum.freeze_panes(1, 0)

    # 2. Work Items sheet
    ws_wi = wb.add_worksheet("Work Items")
    enabled_rule_ids = [r.id for r in ruleset.rules if r.enabled]
    include_assignee = ruleset.output.include_assignee

    wi_headers = ["WI ID", "Type", "Title"]
    if include_assignee:
        wi_headers.append("Assignee")
    wi_headers.extend(["BM Number(s)", "Result", "Failed Rules", "Comments"])
    wi_headers.extend(enabled_rule_ids)
    wi_headers.extend(
        [
            "Mapped RGs",
            "MCR Status",
            "Planned Effort (Scope)",
            "BM RQ1 Demand",
            "Item RQ1 Effort",
            "Window Start",
            "Window End",
            "Required Days",
            "Available Days",
            "Implied FTE",
        ]
    )
    ws_wi.write_row(0, 0, wi_headers, fmt_header)

    for row_idx, wv in enumerate(result.wi_verdicts, start=1):
        wi = wv.work_item
        col = 0
        ws_wi.write_string(row_idx, col, sanitize_excel_cell(wi.wi_id), fmt_plain)
        col += 1
        ws_wi.write_string(row_idx, col, sanitize_excel_cell(wi.wi_type), fmt_plain)
        col += 1
        ws_wi.write_string(row_idx, col, sanitize_excel_cell(wi.title), fmt_wrap)
        col += 1
        if include_assignee:
            ws_wi.write_string(row_idx, col, sanitize_excel_cell(wi.assignee), fmt_plain)
            col += 1
        bm_str = ", ".join(wi.bm_numbers) if wi.bm_numbers else wi.raw_bm_cell
        ws_wi.write_string(row_idx, col, sanitize_excel_cell(bm_str), fmt_plain)
        col += 1
        ws_wi.write_string(row_idx, col, wv.verdict.value, status_fmt(wv.verdict.value))
        col += 1
        ws_wi.write_string(row_idx, col, sanitize_excel_cell(", ".join(wv.failed_rules)), fmt_plain)
        col += 1
        ws_wi.write_string(row_idx, col, sanitize_excel_cell(wv.comments), fmt_wrap)
        col += 1

        for rid in enabled_rule_ids:
            st = _status_for_rule(wv, rid)
            ws_wi.write_string(row_idx, col, st, status_fmt(st))
            col += 1

        supporting = [
            _collect_detail(wv, "mapped_rgs"),
            _collect_detail(wv, "mcr_status"),
            _collect_detail(wv, "planned_effort"),
            _collect_detail(wv, "bm_rq1_demand"),
            str(wi.rq1_effort) if wi.rq1_effort is not None else "",
            _collect_detail(wv, "window_start"),
            _collect_detail(wv, "window_end"),
            _collect_detail(wv, "required_days"),
            _collect_detail(wv, "available_days"),
            _collect_detail(wv, "implied_fte"),
        ]
        for val in supporting:
            ws_wi.write_string(row_idx, col, sanitize_excel_cell(val), fmt_plain)
            col += 1

    ws_wi.freeze_panes(1, 0)
    ws_wi.autofilter(0, 0, max(1, len(result.wi_verdicts)), len(wi_headers) - 1)
    ws_wi.set_column(0, 0, 16)
    ws_wi.set_column(1, 1, 12)
    ws_wi.set_column(2, 2, 36)
    comment_col_idx = 7 if include_assignee else 6
    ws_wi.set_column(comment_col_idx, comment_col_idx, 52)

    # 3. BM Rollup sheet
    ws_bm = wb.add_worksheet("BM Rollup")
    bm_headers = [
        "BM Number",
        "Verdict",
        "WI Count",
        "OK Count",
        "NOT OK Count",
        "Failing Rules",
        "Work Item IDs",
    ]
    ws_bm.write_row(0, 0, bm_headers, fmt_header)
    for r_idx, bv in enumerate(result.bm_verdicts, start=1):
        ws_bm.write_string(r_idx, 0, sanitize_excel_cell(bv.bm_number), fmt_plain)
        ws_bm.write_string(r_idx, 1, bv.verdict.value, status_fmt(bv.verdict.value))
        ws_bm.write_number(r_idx, 2, bv.wi_count, fmt_plain)
        ws_bm.write_number(r_idx, 3, bv.ok_count, fmt_plain)
        ws_bm.write_number(r_idx, 4, bv.not_ok_count, fmt_plain)
        ws_bm.write_string(r_idx, 5, sanitize_excel_cell(", ".join(bv.failing_rules)), fmt_plain)
        ws_bm.write_string(r_idx, 6, sanitize_excel_cell(", ".join(bv.wi_ids)), fmt_wrap)
    ws_bm.freeze_panes(1, 0)
    ws_bm.autofilter(0, 0, max(1, len(result.bm_verdicts)), len(bm_headers) - 1)
    ws_bm.set_column(0, 0, 20)
    ws_bm.set_column(6, 6, 48)

    # 4. Data Quality sheet
    ws_dq = wb.add_worksheet("Data Quality")
    dq_headers = ["Code", "Severity", "Sheet", "Row Ref", "Message"]
    ws_dq.write_row(0, 0, dq_headers, fmt_header)
    for r_idx, dq in enumerate(result.data_quality_findings, start=1):
        ws_dq.write_string(r_idx, 0, sanitize_excel_cell(dq.code), fmt_plain)
        ws_dq.write_string(r_idx, 1, sanitize_excel_cell(dq.severity.value), fmt_plain)
        ws_dq.write_string(r_idx, 2, sanitize_excel_cell(dq.sheet), fmt_plain)
        ws_dq.write_string(r_idx, 3, sanitize_excel_cell(dq.row_ref), fmt_plain)
        ws_dq.write_string(r_idx, 4, sanitize_excel_cell(dq.message), fmt_wrap)
    ws_dq.freeze_panes(1, 0)
    ws_dq.autofilter(0, 0, max(1, len(result.data_quality_findings)), len(dq_headers) - 1)
    ws_dq.set_column(0, 0, 28)
    ws_dq.set_column(4, 4, 70)

    # 5. Rules Applied sheet
    ws_rules = wb.add_worksheet("Rules Applied")
    rules_headers = ["Rule ID", "Name", "Type", "Enabled", "Severity", "Depends On", "Params"]
    ws_rules.write_row(0, 0, rules_headers, fmt_header)
    for r_idx, rc in enumerate(ruleset.rules, start=1):
        ws_rules.write_string(r_idx, 0, sanitize_excel_cell(rc.id), fmt_plain)
        ws_rules.write_string(r_idx, 1, sanitize_excel_cell(rc.name), fmt_plain)
        ws_rules.write_string(r_idx, 2, sanitize_excel_cell(rc.type), fmt_plain)
        ws_rules.write_string(r_idx, 3, str(rc.enabled), fmt_plain)
        ws_rules.write_string(r_idx, 4, rc.severity.value, fmt_plain)
        ws_rules.write_string(r_idx, 5, sanitize_excel_cell(", ".join(rc.depends_on)), fmt_plain)
        ws_rules.write_string(
            r_idx, 6, sanitize_excel_cell(json.dumps(rc.params, sort_keys=True)), fmt_wrap
        )
    ws_rules.freeze_panes(1, 0)
    ws_rules.set_column(0, 2, 22)
    ws_rules.set_column(6, 6, 60)

    wb.close()
    return out_path


def _format_rule_chips(wv: WIVerdict, enabled_rule_ids: list[str]) -> str:
    chips: list[str] = []
    for rid in enabled_rule_ids:
        st = _status_for_rule(wv, rid)
        if st == RuleStatus.PASS.value:
            chips.append(f"{rid}: OK")
        elif st in {RuleStatus.FAIL.value, RuleStatus.ERROR.value, RuleStatus.WARN.value}:
            chips.append(f"{rid}: {st}")
        else:
            chips.append(f"{rid}: {st}")
    return ", ".join(chips)


def write_results_excel(
    result: RunResult,
    ruleset: RulesetConfig,
    out_path: Path,
    *,
    view: str = "wis",
    verdict: str = "ALL",
    rule: str = "",
    wi_type: str = "",
) -> Path:
    """Write an Excel workbook matching the exact tables displayed on the results page."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb = xlsxwriter.Workbook(
        str(out_path),
        {"strings_to_formulas": False, "strings_to_urls": False, "constant_memory": True},
    )

    fmt_header = wb.add_format(
        {
            "bold": True,
            "bg_color": "#1F2937",
            "font_color": "#FFFFFF",
            "border": 1,
            "valign": "vcenter",
        }
    )
    fmt_wrap = wb.add_format({"text_wrap": True, "valign": "top"})
    fmt_plain = wb.add_format({"valign": "top"})
    fmt_ok = wb.add_format({"bg_color": "#DCFCE7", "font_color": "#166534", "bold": True})
    fmt_fail = wb.add_format({"bg_color": "#FEE2E2", "font_color": "#991B1B", "bold": True})

    enabled_rule_ids = [r.id for r in ruleset.rules if r.enabled]
    include_assignee = ruleset.output.include_assignee

    def _write_wis_sheet() -> None:
        ws = wb.add_worksheet("Work Items")
        headers = ["WI ID", "Type", "Title"]
        if include_assignee:
            headers.append("Assignee")
        headers.extend(["BM Number(s)", "Result", "Failed Rules", "Rules", "Comments"])
        for c, h in enumerate(headers):
            ws.write_string(0, c, h, fmt_header)

        r_idx = 1
        for wv in result.wi_verdicts:
            if verdict == "OK" and wv.verdict != Verdict.OK:
                continue
            if verdict == "NOT_OK" and wv.verdict != Verdict.NOT_OK:
                continue
            if rule and rule not in wv.failed_rules:
                continue
            if wi_type and wv.work_item.wi_type != wi_type:
                continue

            wi = wv.work_item
            bm_text = ", ".join(wi.bm_numbers) if wi.bm_numbers else wi.raw_bm_cell
            result_text = "✓ OK" if wv.verdict == Verdict.OK else "✗ NOT OK"
            result_fmt = fmt_ok if wv.verdict == Verdict.OK else fmt_fail
            failed_text = ", ".join(wv.failed_rules)
            rules_text = _format_rule_chips(wv, enabled_rule_ids)

            col = 0
            ws.write_string(r_idx, col, sanitize_excel_cell(wi.wi_id), fmt_plain)
            col += 1
            ws.write_string(r_idx, col, sanitize_excel_cell(wi.wi_type), fmt_plain)
            col += 1
            ws.write_string(r_idx, col, sanitize_excel_cell(wi.title), fmt_wrap)
            col += 1
            if include_assignee:
                ws.write_string(r_idx, col, sanitize_excel_cell(wi.assignee), fmt_plain)
                col += 1
            ws.write_string(r_idx, col, sanitize_excel_cell(bm_text), fmt_plain)
            col += 1
            ws.write_string(r_idx, col, result_text, result_fmt)
            col += 1
            ws.write_string(r_idx, col, sanitize_excel_cell(failed_text), fmt_plain)
            col += 1
            ws.write_string(r_idx, col, sanitize_excel_cell(rules_text), fmt_wrap)
            col += 1
            ws.write_string(r_idx, col, sanitize_excel_cell(wv.comments), fmt_wrap)
            r_idx += 1

        ws.freeze_panes(1, 0)
        ws.set_column(0, 1, 18)
        ws.set_column(2, 2, 36)
        ws.set_column(len(headers) - 2, len(headers) - 1, 48)

    def _write_bms_sheet() -> None:
        ws = wb.add_worksheet("BM Rollup")
        headers = [
            "BM Number",
            "Verdict",
            "WI Count",
            "OK",
            "NOT OK",
            "Failing Rules",
            "Work Items",
        ]
        for c, h in enumerate(headers):
            ws.write_string(0, c, h, fmt_header)

        for r_idx, bv in enumerate(result.bm_verdicts, start=1):
            verdict_text = "✓ OK" if bv.verdict == Verdict.OK else "✗ NOT OK"
            verdict_fmt = fmt_ok if bv.verdict == Verdict.OK else fmt_fail
            ws.write_string(r_idx, 0, sanitize_excel_cell(bv.bm_number), fmt_plain)
            ws.write_string(r_idx, 1, verdict_text, verdict_fmt)
            ws.write_number(r_idx, 2, bv.wi_count, fmt_plain)
            ws.write_number(r_idx, 3, bv.ok_count, fmt_plain)
            ws.write_number(r_idx, 4, bv.not_ok_count, fmt_plain)
            ws.write_string(r_idx, 5, sanitize_excel_cell(", ".join(bv.failing_rules)), fmt_plain)
            ws.write_string(r_idx, 6, sanitize_excel_cell(", ".join(bv.wi_ids)), fmt_wrap)

        ws.freeze_panes(1, 0)
        ws.set_column(0, 1, 20)
        ws.set_column(5, 6, 40)

    def _write_dq_sheet() -> None:
        ws = wb.add_worksheet("Data Quality")
        headers = ["Code", "Severity", "Sheet", "Row", "Message"]
        for c, h in enumerate(headers):
            ws.write_string(0, c, h, fmt_header)

        for r_idx, dq in enumerate(result.data_quality_findings, start=1):
            ws.write_string(r_idx, 0, sanitize_excel_cell(dq.code), fmt_plain)
            ws.write_string(r_idx, 1, sanitize_excel_cell(dq.severity.value), fmt_plain)
            ws.write_string(r_idx, 2, sanitize_excel_cell(dq.sheet), fmt_plain)
            ws.write_string(r_idx, 3, sanitize_excel_cell(dq.row_ref), fmt_plain)
            ws.write_string(r_idx, 4, sanitize_excel_cell(dq.message), fmt_wrap)

        ws.freeze_panes(1, 0)
        ws.set_column(0, 3, 22)
        ws.set_column(4, 4, 65)

    sheet_order = {
        "wis": [_write_wis_sheet, _write_bms_sheet, _write_dq_sheet],
        "bms": [_write_bms_sheet, _write_wis_sheet, _write_dq_sheet],
        "dq": [_write_dq_sheet, _write_wis_sheet, _write_bms_sheet],
    }.get(view, [_write_wis_sheet, _write_bms_sheet, _write_dq_sheet])

    for writer in sheet_order:
        writer()

    wb.close()
    return out_path
