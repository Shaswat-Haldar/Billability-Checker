"""Excel readers for RQO exports and MCR plans using calamine with openpyxl fallback."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Literal

import pandas as pd

from billability.config.schema import MCRSchemaMapping, RQOSchemaMapping
from billability.domain.exceptions import DataValidationError
from billability.domain.models import (
    BMRecord,
    DataQualityFinding,
    DataQualitySeverity,
    WorkItem,
)
from billability.ingestion.normalisers import (
    normalize_text,
    parse_bm_cell,
    parse_date,
    parse_decimal,
)
from billability.ingestion.xlsx_stream import (
    StreamingUnsupportedError,
    list_sheet_names,
    stream_columns,
)
from billability.validation.data_quality import check_mcr_staleness

_QUANT_3 = Decimal("0.001")


@dataclass(frozen=True)
class RQOLoadResult:
    """Result of loading and normalising an RQO workbook."""

    work_items: tuple[WorkItem, ...]
    bm_set: frozenset[str]
    sheets_read: tuple[str, ...]
    sheets_ignored: tuple[str, ...]
    findings: tuple[DataQualityFinding, ...]


@dataclass(frozen=True)
class MCRLoadResult:
    """Result of loading, filtering, and aggregating an MCR workbook."""

    bm_records: dict[str, BMRecord]
    total_rows: int
    distinct_mcr_ids: int
    record_dates: frozenset[date]
    findings: tuple[DataQualityFinding, ...]


def _has_calamine() -> bool:
    try:
        import python_calamine  # noqa: F401

        return True
    except ImportError:
        return False


def _excel_engine(path: Path) -> Literal["calamine", "openpyxl"]:
    if _has_calamine():
        return "calamine"
    if path.suffix.lower() == ".xls":
        raise DataValidationError(
            "Reading .xls files requires python-calamine, which is not available."
        )
    return "openpyxl"


def _match_columns(
    actual_columns: list[Any],
    required_logical_to_name: dict[str, str],
) -> tuple[dict[str, str], list[str], list[str]]:
    """Match required columns by exact name after trimming and case-folding.

    Returns:
        (logical_to_actual_col, missing_names, unexpected_names)
    """
    norm_to_actual: dict[str, str] = {}
    for col in actual_columns:
        col_str = str(col)
        norm = normalize_text(col_str).casefold()
        if norm and norm not in norm_to_actual:
            norm_to_actual[norm] = col_str

    logical_to_actual: dict[str, str] = {}
    missing: list[str] = []
    matched_norms: set[str] = set()

    for logical, expected_name in required_logical_to_name.items():
        norm_expected = normalize_text(expected_name).casefold()
        if norm_expected in norm_to_actual:
            logical_to_actual[logical] = norm_to_actual[norm_expected]
            matched_norms.add(norm_expected)
        else:
            missing.append(expected_name)

    unexpected = [actual for norm, actual in norm_to_actual.items() if norm not in matched_norms]
    return logical_to_actual, missing, unexpected


def _cell_to_str(val: Any) -> str:
    """Convert a calamine cell value to string without float '.0' corruption on integers."""
    if val is None or val == "":
        return ""
    if isinstance(val, bool):
        return str(val)
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        return str(val)
    return str(val)


def _open_workbook_sheets(
    path: Path, engine: Literal["calamine", "openpyxl"]
) -> tuple[Any, list[str]]:
    if engine == "calamine":
        from python_calamine import CalamineWorkbook

        wb = CalamineWorkbook.from_path(path)
        return wb, [str(s) for s in wb.sheet_names]
    xf = pd.ExcelFile(path, engine="openpyxl")
    return xf, [str(s) for s in xf.sheet_names]


def _read_sheet_header_and_df(
    wb: Any,
    sheet: str,
    engine: Literal["calamine", "openpyxl"],
    required_cols: dict[str, str],
) -> tuple[dict[str, str], list[str], list[str], pd.DataFrame | None]:
    """Read a sheet once, match required columns, and return only those columns as a DataFrame."""
    if engine == "calamine":
        rows = wb.get_sheet_by_name(sheet).to_python(skip_empty_area=False)
        if not rows:
            return {}, list(required_cols.values()), [], None
        headers = [str(c) if c is not None else "" for c in rows[0]]
        col_map, missing, unexpected = _match_columns(headers, required_cols)
        if missing:
            return col_map, missing, unexpected, None
        header_to_idx = {h: idx for idx, h in enumerate(headers)}
        selected_cols = list(col_map.values())
        indices = [header_to_idx[c] for c in selected_cols]
        data = [[_cell_to_str(r[i]) if i < len(r) else "" for i in indices] for r in rows[1:]]
        return col_map, [], unexpected, pd.DataFrame(data, columns=selected_cols)

    header_df = pd.read_excel(wb, sheet_name=sheet, nrows=0)
    col_map, missing, unexpected = _match_columns(list(header_df.columns), required_cols)
    if missing:
        return col_map, missing, unexpected, None
    usecols = list(col_map.values())
    df = pd.read_excel(wb, sheet_name=sheet, usecols=usecols, dtype=str)
    return col_map, [], unexpected, df


def load_rqo_workbook(
    path: Path,
    mapping: RQOSchemaMapping,
    *,
    bm_pattern: str = r"BM-\d{8}_\d{3}",
    max_rows: int = 500_000,
) -> RQOLoadResult:
    """Load RQO sheets, drop unused columns, normalise fields, and deduplicate by WI ID."""
    engine = _excel_engine(path)
    try:
        wb, all_sheets = _open_workbook_sheets(path, engine)
    except Exception as exc:
        raise DataValidationError(f"Failed to open Excel workbook {path.name}: {exc}") from exc

    exclude_set = {s.casefold() for s in mapping.exclude_sheets}
    include_list = list(mapping.include_sheets)

    required_cols = {
        "wi_id": mapping.wi_id,
        "wi_type": mapping.wi_type,
        "title": mapping.title,
        "bm_number": mapping.bm_number,
        "rq1_effort": mapping.rq1_effort,
        "lc_state": mapping.lc_state,
        "assignee": mapping.assignee,
    }

    if include_list:
        missing_sheets = [s for s in include_list if s not in all_sheets]
        if missing_sheets:
            raise DataValidationError(
                f"RQO workbook is missing configured sheets: {', '.join(missing_sheets)}"
            )
        candidate_sheets = include_list
        ignored_sheets = [s for s in all_sheets if s not in include_list]
    else:
        candidate_sheets = [s for s in all_sheets if s.casefold() not in exclude_set]
        ignored_sheets = [s for s in all_sheets if s.casefold() in exclude_set]

    findings: list[DataQualityFinding] = []
    sheets_read: list[str] = []
    work_items: list[WorkItem] = []
    seen_wi_ids: dict[str, str] = {}
    bm_set: set[str] = set()
    total_rows_loaded = 0

    for sheet in candidate_sheets:
        col_map, missing, unexpected, df = _read_sheet_header_and_df(
            wb, sheet, engine, required_cols
        )
        if missing or df is None:
            if include_list:
                raise DataValidationError(
                    f"RQO sheet '{sheet}' is missing required columns: {', '.join(missing)}. "
                    f"Unexpected columns: {', '.join(unexpected[:10])}",
                    missing_columns=missing,
                    unexpected_columns=unexpected,
                )
            findings.append(
                DataQualityFinding(
                    code="RQO_SHEET_SKIPPED_MISSING_COLS",
                    severity=DataQualitySeverity.WARNING,
                    sheet=sheet,
                    message=(
                        f"Skipped sheet '{sheet}': missing required columns ({', '.join(missing)})."
                    ),
                )
            )
            ignored_sheets.append(sheet)
            continue

        if df.empty:
            findings.append(
                DataQualityFinding(
                    code="RQO_EMPTY_SHEET",
                    severity=DataQualitySeverity.WARNING,
                    sheet=sheet,
                    message=f"Sheet '{sheet}' contains no data rows.",
                )
            )
            sheets_read.append(sheet)
            continue

        total_rows_loaded += len(df)
        if total_rows_loaded > max_rows:
            raise DataValidationError(f"RQO workbook exceeds maximum allowed rows ({max_rows:,}).")

        sheets_read.append(sheet)

        wi_id_col = col_map["wi_id"]
        wi_type_col = col_map["wi_type"]
        title_col = col_map["title"]
        bm_col = col_map["bm_number"]
        effort_col = col_map["rq1_effort"]
        lc_col = col_map["lc_state"]
        assignee_col = col_map["assignee"]

        usecols = list(col_map.values())
        records = df[usecols].to_dict(orient="records")
        for idx, row in enumerate(records, start=2):
            wi_id = normalize_text(row.get(wi_id_col))
            if not wi_id:
                findings.append(
                    DataQualityFinding(
                        code="RQO_MISSING_WI_ID",
                        severity=DataQualitySeverity.WARNING,
                        sheet=sheet,
                        row_ref=f"row {idx}",
                        message=f"Row {idx} in sheet '{sheet}' has a blank ID and was skipped.",
                    )
                )
                continue

            if wi_id in seen_wi_ids:
                findings.append(
                    DataQualityFinding(
                        code="RQO_DUPLICATE_WI_ID",
                        severity=DataQualitySeverity.WARNING,
                        sheet=sheet,
                        row_ref=f"row {idx}",
                        message=(
                            f"Duplicate WI ID '{wi_id}' in sheet '{sheet}' (row {idx}); "
                            f"keeping first occurrence from sheet '{seen_wi_ids[wi_id]}'."
                        ),
                    )
                )
                continue
            seen_wi_ids[wi_id] = sheet

            wi_type = normalize_text(row.get(wi_type_col))
            title = normalize_text(row.get(title_col))
            lc_state = normalize_text(row.get(lc_col))
            assignee = normalize_text(row.get(assignee_col))

            valid_bms, malformed_bms, raw_bm = parse_bm_cell(row.get(bm_col), bm_pattern)
            bm_set.update(valid_bms)
            if malformed_bms:
                findings.append(
                    DataQualityFinding(
                        code="RQO_MALFORMED_BM",
                        severity=DataQualitySeverity.WARNING,
                        sheet=sheet,
                        row_ref=f"row {idx}",
                        message=(
                            f"WI '{wi_id}' has malformed BM token(s): {', '.join(malformed_bms)}."
                        ),
                    )
                )

            rq1_effort, invalid_effort = parse_decimal(row.get(effort_col))
            if invalid_effort:
                findings.append(
                    DataQualityFinding(
                        code="RQO_NON_NUMERIC_EFFORT",
                        severity=DataQualitySeverity.WARNING,
                        sheet=sheet,
                        row_ref=f"row {idx}",
                        message=f"WI '{wi_id}' has non-numeric RQ1 Effort.",
                    )
                )

            work_items.append(
                WorkItem(
                    wi_id=wi_id,
                    wi_type=wi_type,
                    title=title,
                    raw_bm_cell=raw_bm,
                    bm_numbers=valid_bms,
                    malformed_bms=malformed_bms,
                    rq1_effort=rq1_effort,
                    lc_state=lc_state,
                    assignee=assignee,
                    source_sheet=sheet,
                )
            )

    if not sheets_read:
        raise DataValidationError("RQO workbook contains no readable sheets with required columns.")

    return RQOLoadResult(
        work_items=tuple(work_items),
        bm_set=frozenset(bm_set),
        sheets_read=tuple(sheets_read),
        sheets_ignored=tuple(ignored_sheets),
        findings=tuple(findings),
    )


def _to_decimal_3(val: float) -> Decimal:
    return Decimal(str(val)).quantize(_QUANT_3, rounding=ROUND_HALF_UP)


_MCR_LOGICAL_COLS = (
    "mcr_id",
    "resource_group_id",
    "status",
    "planned_effort",
    "start_date",
    "end_date",
    "record_date",
    "unit",
)


@dataclass
class _MCRScan:
    target_sheet: str
    total_rows: int
    distinct_mcr_ids: int
    bad_unit_count: int
    bad_units: list[str]
    record_values: list[str]
    filtered: pd.DataFrame


def _scan_mcr_streaming(
    path: Path,
    mapping: MCRSchemaMapping,
    *,
    rqo_bm_set: frozenset[str],
    max_rows: int,
) -> _MCRScan | None:
    """Single-pass streaming scan of an MCR .xlsx file; returns None to fall back to legacy."""
    if path.suffix.lower() != ".xlsx":
        return None

    path_str = str(path)
    try:
        sheets = list_sheet_names(path_str)
    except StreamingUnsupportedError:
        return None

    if not sheets:
        raise DataValidationError("MCR workbook has no sheets.")
    target_sheet = "Sheet1" if "Sheet1" in sheets else sheets[0]

    header_names = [
        mapping.mcr_id,
        mapping.resource_group_id,
        mapping.status,
        mapping.planned_effort,
        mapping.start_date,
        mapping.end_date,
        mapping.record_date,
        mapping.unit,
    ]
    try:
        missing, row_iter = stream_columns(
            path_str,
            target_sheet,
            header_names,
            normalise_header=lambda s: normalize_text(s).casefold(),
        )
    except StreamingUnsupportedError:
        return None

    if missing:
        return None

    expected_unit = mapping.expected_unit.strip().upper()
    total_rows = 0
    distinct_ids: set[str] = set()
    bad_unit_count = 0
    bad_unit_set: set[str] = set()
    seen_records: set[str] = set()
    record_values: list[str] = []
    kept_rows: list[tuple[str, str, str, str, str, str, str, str]] = []

    try:
        for row in row_iter:
            total_rows += 1
            if total_rows > max_rows:
                raise DataValidationError(
                    f"MCR workbook has {total_rows:,} rows, exceeding maximum of {max_rows:,}."
                )

            mcr_id = _cell_to_str(row[0]).strip().upper()
            if mcr_id:
                distinct_ids.add(mcr_id)

            unit_val = _cell_to_str(row[7]).strip().upper()
            if unit_val != expected_unit:
                bad_unit_count += 1
                if unit_val:
                    bad_unit_set.add(unit_val)

            raw_rec = _cell_to_str(row[6])
            if raw_rec != "" and raw_rec not in seen_records:
                seen_records.add(raw_rec)
                record_values.append(raw_rec)

            if mcr_id in rqo_bm_set:
                kept_rows.append(
                    (
                        mcr_id,
                        _cell_to_str(row[1]),
                        _cell_to_str(row[2]),
                        _cell_to_str(row[3]),
                        _cell_to_str(row[4]),
                        _cell_to_str(row[5]),
                        raw_rec,
                        unit_val,
                    )
                )
    except StreamingUnsupportedError:
        return None

    if total_rows == 0:
        raise DataValidationError(f"MCR sheet '{target_sheet}' is empty.")

    filtered = pd.DataFrame(kept_rows, columns=list(_MCR_LOGICAL_COLS))
    return _MCRScan(
        target_sheet=target_sheet,
        total_rows=total_rows,
        distinct_mcr_ids=len(distinct_ids),
        bad_unit_count=bad_unit_count,
        bad_units=sorted(bad_unit_set),
        record_values=record_values,
        filtered=filtered,
    )


def _scan_mcr_legacy(
    path: Path,
    mapping: MCRSchemaMapping,
    *,
    rqo_bm_set: frozenset[str],
    max_rows: int,
) -> _MCRScan:
    """Whole-sheet fallback MCR loader using calamine or openpyxl."""
    engine = _excel_engine(path)
    try:
        wb, sheets = _open_workbook_sheets(path, engine)
    except Exception as exc:
        raise DataValidationError(f"Failed to open Excel workbook {path.name}: {exc}") from exc

    if not sheets:
        raise DataValidationError("MCR workbook has no sheets.")
    target_sheet = "Sheet1" if "Sheet1" in sheets else sheets[0]

    required_cols = {
        "mcr_id": mapping.mcr_id,
        "resource_group_id": mapping.resource_group_id,
        "status": mapping.status,
        "planned_effort": mapping.planned_effort,
        "start_date": mapping.start_date,
        "end_date": mapping.end_date,
        "record_date": mapping.record_date,
        "unit": mapping.unit,
    }

    col_map, missing, unexpected, df = _read_sheet_header_and_df(
        wb, target_sheet, engine, required_cols
    )
    if missing or df is None:
        raise DataValidationError(
            f"MCR sheet '{target_sheet}' is missing required columns: {', '.join(missing)}. "
            f"Unexpected columns: {', '.join(unexpected[:10])}",
            missing_columns=missing,
            unexpected_columns=unexpected,
        )

    total_rows = len(df)
    if total_rows > max_rows:
        raise DataValidationError(
            f"MCR workbook has {total_rows:,} rows, exceeding maximum of {max_rows:,}."
        )

    if df.empty:
        raise DataValidationError(f"MCR sheet '{target_sheet}' is empty.")

    mcr_id_col = col_map["mcr_id"]
    record_col = col_map["record_date"]
    unit_col = col_map["unit"]

    df[mcr_id_col] = df[mcr_id_col].fillna("").astype(str).str.strip().str.upper()
    distinct_mcr_ids = int(df.loc[df[mcr_id_col] != "", mcr_id_col].nunique())

    units = df[unit_col].fillna("").astype(str).str.strip().str.upper()
    expected_unit = mapping.expected_unit.strip().upper()
    bad_unit_count = int((units != expected_unit).sum())
    bad_units = sorted(set(units[units != expected_unit].unique()) - {""}) if bad_unit_count else []

    record_values = [str(v) for v in df[record_col].dropna().unique() if str(v) != ""]

    filtered = df[df[mcr_id_col].isin(rqo_bm_set)].copy()
    rename_map = {col_map[k]: k for k in _MCR_LOGICAL_COLS}
    filtered = filtered.rename(columns=rename_map)

    return _MCRScan(
        target_sheet=target_sheet,
        total_rows=total_rows,
        distinct_mcr_ids=distinct_mcr_ids,
        bad_unit_count=bad_unit_count,
        bad_units=bad_units,
        record_values=record_values,
        filtered=filtered,
    )


def load_mcr_workbook(
    path: Path,
    mapping: MCRSchemaMapping,
    *,
    rqo_bm_set: frozenset[str],
    required_rg_ids: list[str],
    reference_date: date,
    stale_after_days: int = 30,
    max_rows: int = 500_000,
) -> MCRLoadResult:
    """Load MCR plan, validate columns, filter early to rqo_bm_set, and aggregate per BM."""
    scan = _scan_mcr_streaming(path, mapping, rqo_bm_set=rqo_bm_set, max_rows=max_rows)
    if scan is None:
        scan = _scan_mcr_legacy(path, mapping, rqo_bm_set=rqo_bm_set, max_rows=max_rows)

    target_sheet = scan.target_sheet
    total_rows = scan.total_rows
    distinct_mcr_ids = scan.distinct_mcr_ids
    expected_unit = mapping.expected_unit.strip().upper()
    findings: list[DataQualityFinding] = []

    if scan.bad_unit_count > 0:
        findings.append(
            DataQualityFinding(
                code="MCR_UNEXPECTED_UNIT",
                severity=DataQualitySeverity.WARNING,
                sheet=target_sheet,
                message=(
                    f"{scan.bad_unit_count} MCR row(s) have Unit of Measure != '{expected_unit}' "
                    f"(found: {', '.join(scan.bad_units[:5]) or 'blank'})."
                ),
            )
        )

    record_dates: set[date] = set()
    for raw_rec in scan.record_values:
        parsed_rec, is_bad = parse_date(raw_rec)
        if parsed_rec is not None:
            record_dates.add(parsed_rec)
        elif is_bad:
            findings.append(
                DataQualityFinding(
                    code="MCR_UNPARSEABLE_RECORD_DATE",
                    severity=DataQualitySeverity.WARNING,
                    sheet=target_sheet,
                    message=(
                        f"Unparseable Record Date value encountered: '{normalize_text(raw_rec)}'."
                    ),
                )
            )

    findings.extend(
        check_mcr_staleness(
            record_dates,
            reference_date=reference_date,
            stale_after_days=stale_after_days,
        )
    )

    filtered = scan.filtered
    if filtered.empty:
        return MCRLoadResult(
            bm_records={},
            total_rows=total_rows,
            distinct_mcr_ids=distinct_mcr_ids,
            record_dates=frozenset(record_dates),
            findings=tuple(findings),
        )

    mcr_id_col = "mcr_id"
    rg_col = "resource_group_id"
    status_col = "status"
    effort_col = "planned_effort"
    start_col = "start_date"
    end_col = "end_date"

    # Normalise string columns on filtered subset
    filtered[rg_col] = filtered[rg_col].fillna("").astype(str).str.strip()
    filtered[status_col] = filtered[status_col].fillna("").astype(str).str.strip().str.upper()

    # Parse Planned Efforts vectorised
    raw_effort = (
        filtered[effort_col].fillna("").astype(str).str.strip().str.replace(",", "", regex=False)
    )
    numeric_effort = pd.to_numeric(raw_effort, errors="coerce")
    bad_effort_mask = (raw_effort != "") & numeric_effort.isna()
    bad_effort_count = int(bad_effort_mask.sum())
    if bad_effort_count > 0:
        findings.append(
            DataQualityFinding(
                code="MCR_NON_NUMERIC_EFFORT",
                severity=DataQualitySeverity.WARNING,
                sheet=target_sheet,
                message=f"{bad_effort_count} matched MCR row(s) have non-numeric Planned Efforts.",
            )
        )
    filtered["_effort"] = numeric_effort.fillna(0.0)

    # Parse dates on unique date strings
    start_parsed, bad_starts = _parse_date_series(filtered[start_col])
    end_parsed, bad_ends = _parse_date_series(filtered[end_col])
    if bad_starts > 0 or bad_ends > 0:
        findings.append(
            DataQualityFinding(
                code="MCR_UNPARSEABLE_DATES",
                severity=DataQualitySeverity.WARNING,
                sheet=target_sheet,
                message=(
                    f"Matched MCR rows contain unparseable dates "
                    f"(start: {bad_starts}, end: {bad_ends})."
                ),
            )
        )
    filtered["_start"] = start_parsed
    filtered["_end"] = end_parsed

    inverted_mask = (
        filtered["_start"].notna()
        & filtered["_end"].notna()
        & (filtered["_end"] < filtered["_start"])
    )
    inverted_count = int(inverted_mask.sum())
    if inverted_count > 0:
        findings.append(
            DataQualityFinding(
                code="MCR_INVERTED_DATES",
                severity=DataQualitySeverity.WARNING,
                sheet=target_sheet,
                message=f"{inverted_count} matched MCR row(s) have End Date < Start Date.",
            )
        )

    target_rg_set = set(required_rg_ids)
    filtered["_in_target_rg"] = filtered[rg_col].isin(target_rg_set)

    bm_records: dict[str, BMRecord] = {}
    for bm_id_raw, grp in filtered.groupby(mcr_id_col, sort=True):
        bm_id = str(bm_id_raw)
        rgs = frozenset(str(x) for x in grp[rg_col].unique() if x)
        statuses = frozenset(str(x) for x in grp[status_col].unique() if x)

        all_effort = _to_decimal_3(float(grp["_effort"].sum()))
        target_grp = grp[grp["_in_target_rg"]]
        target_effort = _to_decimal_3(float(target_grp["_effort"].sum()))

        w_start_all, w_end_all, vary_all = _compute_window(grp)
        w_start_tgt, w_end_tgt, vary_tgt = _compute_window(target_grp)

        bm_records[bm_id] = BMRecord(
            bm_number=bm_id,
            resource_groups=rgs,
            statuses=statuses,
            planned_effort_target_rgs=target_effort,
            planned_effort_all_rgs=all_effort,
            window_start_target_rgs=w_start_tgt,
            window_end_target_rgs=w_end_tgt,
            window_start_all_rgs=w_start_all,
            window_end_all_rgs=w_end_all,
            dates_vary_target_rgs=vary_tgt,
            dates_vary_all_rgs=vary_all,
            row_count=len(grp),
        )

    return MCRLoadResult(
        bm_records=bm_records,
        total_rows=total_rows,
        distinct_mcr_ids=distinct_mcr_ids,
        record_dates=frozenset(record_dates),
        findings=tuple(findings),
    )


def _parse_date_series(series: pd.Series) -> tuple[pd.Series, int]:
    """Parse a string Series into datetime.date objects using unique-value memoisation."""
    unique_vals = series.dropna().unique()
    cache: dict[Any, date | None] = {}
    bad_count = 0
    for val in unique_vals:
        parsed, is_bad = parse_date(val)
        cache[val] = parsed
        if is_bad:
            bad_count += int((series == val).sum())
    return series.map(cache), bad_count


def _compute_window(grp: pd.DataFrame) -> tuple[date | None, date | None, bool]:
    """Compute (min_start, max_end, dates_vary) for a scope DataFrame."""
    if grp.empty:
        return None, None, False
    pos = grp[grp["_effort"] > 0]
    scope = pos if not pos.empty else grp

    starts = [d for d in scope["_start"].dropna().tolist() if isinstance(d, date)]
    ends = [d for d in scope["_end"].dropna().tolist() if isinstance(d, date)]
    min_start = min(starts) if starts else None
    max_end = max(ends) if ends else None
    vary = len(set(starts)) > 1 or len(set(ends)) > 1
    return min_start, max_end, vary
