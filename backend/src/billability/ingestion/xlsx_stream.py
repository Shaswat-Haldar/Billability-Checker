"""Low-memory chunked XML streaming reader for .xlsx worksheets."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable, Iterator, Sequence
from datetime import date, datetime, timedelta
from html import unescape
from typing import IO

_CHUNK_SIZE = 1024 * 1024  # 1 MiB
_MAX_ROW_BUFFER_BYTES = 64 * 1024 * 1024  # 64 MiB

_BUILTIN_DATE_NUMFMTS = frozenset(
    set(range(14, 23)) | set(range(27, 37)) | set(range(45, 48)) | set(range(50, 59))
)

_EPOCH_1900 = datetime(1899, 12, 30)
_EPOCH_1904 = datetime(1904, 1, 1)

_QUOTED_RE = re.compile(r'"[^"]*"')
_BRACKET_RE = re.compile(r"\[[^\]]*\]")
_ESCAPED_RE = re.compile(r"\\.")
_DATE_TOKEN_RE = re.compile(r"(?:am/pm|a/p|[ymdhis])", re.IGNORECASE)

_ROW_START_RE = re.compile(rb"<row\b[^>]*?(?:/>|>)")
_ROW_R_ATTR_RE = re.compile(r'<row\b[^>]*?\br="(\d+)"')
_ROW_END_TAG = b"</row>"
_CELL_TAG_RE = re.compile(
    r"<c\b([^>]*?)(?:/>|>(.*?)</c>)",
    re.DOTALL,
)
_ATTR_R_RE = re.compile(r'\br="([A-Z]+)\d+"')
_ATTR_T_RE = re.compile(r'\bt="([^"]*)"')
_ATTR_S_RE = re.compile(r'\bs="(\d+)"')
_V_TAG_RE = re.compile(r"<v(?:\s[^>]*)?>(.*?)</v>", re.DOTALL)
_IS_TAG_RE = re.compile(r"<is(?:\s[^>]*)?>(.*?)</is>", re.DOTALL)
_RPH_TAG_RE = re.compile(r"<rPh\b[^>]*>.*?</rPh>", re.DOTALL)
_T_TAG_RE = re.compile(r"<t(?:\s[^>]*)?>(.*?)</t>", re.DOTALL)


class StreamingUnsupportedError(Exception):
    """Raised when an .xlsx file cannot be safely streamed and must fall back."""


def col_letters_to_index(letters: str) -> int:
    """Convert Excel column letters (e.g. 'A' -> 0, 'AA' -> 26) to a 0-based index."""
    if not letters or not letters.isalpha():
        raise ValueError(f"Invalid column letters: {letters!r}")
    idx = 0
    for ch in letters.upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _is_date_format_code(code: str) -> bool:
    cleaned = _QUOTED_RE.sub("", code)
    cleaned = _BRACKET_RE.sub("", cleaned)
    cleaned = _ESCAPED_RE.sub("", cleaned)
    return bool(_DATE_TOKEN_RE.search(cleaned))


def _resolve_workbook_sheets(
    zf: zipfile.ZipFile,
) -> tuple[list[tuple[str, str]], bool]:
    """Return ([(sheet_name, zip_member_path), ...], date1904) from workbook.xml."""
    try:
        wb_bytes = zf.read("xl/workbook.xml")
        rels_bytes = zf.read("xl/_rels/workbook.xml.rels")
    except KeyError as exc:
        raise StreamingUnsupportedError(f"Missing workbook metadata: {exc}") from exc

    if b"<!DOCTYPE" in wb_bytes or b"<!ENTITY" in wb_bytes:
        raise StreamingUnsupportedError("DTD/ENTITY declarations are not allowed in workbook.xml")
    if b"<!DOCTYPE" in rels_bytes or b"<!ENTITY" in rels_bytes:
        raise StreamingUnsupportedError("DTD/ENTITY declarations are not allowed in rels")

    try:
        # DTD/ENTITY rejected above; stdlib expat disables external entities (no defusedxml dep)
        wb_root = ET.fromstring(wb_bytes)  # nosec B314
        rels_root = ET.fromstring(rels_bytes)  # nosec B314
    except ET.ParseError as exc:
        raise StreamingUnsupportedError(f"Malformed workbook XML: {exc}") from exc

    rel_map: dict[str, str] = {}
    for elem in rels_root:
        if _local_name(elem.tag) == "Relationship":
            rid = elem.attrib.get("Id")
            target = elem.attrib.get("Target")
            if rid and target:
                norm_target = target.lstrip("/")
                if not norm_target.startswith("xl/"):
                    norm_target = f"xl/{norm_target}"
                rel_map[rid] = norm_target

    date1904 = False
    sheets: list[tuple[str, str]] = []
    for elem in wb_root.iter():
        lname = _local_name(elem.tag)
        if lname == "workbookPr":
            val = elem.attrib.get("date1904", "")
            date1904 = val in {"1", "true", "True"}
        elif lname == "sheet":
            name = elem.attrib.get("name")
            rid = None
            for attr_k, attr_v in elem.attrib.items():
                if attr_k == "id" or attr_k.endswith("}id"):
                    rid = attr_v
                    break
            if name is not None and rid is not None and rid in rel_map:
                sheets.append((name, rel_map[rid]))

    if not sheets:
        raise StreamingUnsupportedError("No sheets found in xl/workbook.xml")
    return sheets, date1904


def list_sheet_names(path: str) -> list[str]:
    """Return worksheet names in workbook order using zip metadata only."""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            sheets, _ = _resolve_workbook_sheets(zf)
            return [name for name, _ in sheets]
    except StreamingUnsupportedError:
        raise
    except Exception as exc:
        raise StreamingUnsupportedError(f"Cannot list sheets for {path}: {exc}") from exc


def _load_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    """Stream-parse xl/sharedStrings.xml into a list of strings, ignoring phonetic text."""
    try:
        member = zf.open("xl/sharedStrings.xml", "r")
    except KeyError:
        return []

    strings: list[str] = []
    try:
        with member:
            # stdlib expat disables external entities; XML is inside validated .xlsx zip
            for event, elem in ET.iterparse(member, events=("end",)):  # nosec B314
                if event == "end" and _local_name(elem.tag) == "si":
                    parts: list[str] = []
                    _collect_si_text(elem, parts)
                    strings.append("".join(parts))
                    elem.clear()
    except ET.ParseError as exc:
        raise StreamingUnsupportedError(f"Malformed sharedStrings.xml: {exc}") from exc
    return strings


def _collect_si_text(elem: ET.Element, parts: list[str]) -> None:
    for child in elem:
        lname = _local_name(child.tag)
        if lname == "rPh":
            continue
        if lname == "t":
            if child.text:
                parts.append(child.text)
        else:
            _collect_si_text(child, parts)


def _load_date_style_indices(zf: zipfile.ZipFile) -> set[int]:
    """Return cellXfs style indices whose number format represents a date or datetime."""
    try:
        styles_bytes = zf.read("xl/styles.xml")
    except KeyError:
        return set()

    if b"<!DOCTYPE" in styles_bytes or b"<!ENTITY" in styles_bytes:
        raise StreamingUnsupportedError("DTD/ENTITY declarations are not allowed in styles.xml")

    try:
        # DTD/ENTITY rejected above; stdlib expat disables external entities
        root = ET.fromstring(styles_bytes)  # nosec B314
    except ET.ParseError as exc:
        raise StreamingUnsupportedError(f"Malformed styles.xml: {exc}") from exc

    custom_date_fmts: set[int] = set()
    for elem in root.iter():
        if _local_name(elem.tag) == "numFmt":
            fmt_id_str = elem.attrib.get("numFmtId")
            code = elem.attrib.get("formatCode", "")
            if fmt_id_str is not None and fmt_id_str.isdigit():
                fmt_id = int(fmt_id_str)
                if fmt_id in _BUILTIN_DATE_NUMFMTS or _is_date_format_code(code):
                    custom_date_fmts.add(fmt_id)

    date_xf_indices: set[int] = set()
    for elem in root.iter():
        if _local_name(elem.tag) == "cellXfs":
            xf_idx = 0
            for child in elem:
                if _local_name(child.tag) == "xf":
                    num_fmt_str = child.attrib.get("numFmtId")
                    if num_fmt_str is not None and num_fmt_str.isdigit():
                        num_fmt_id = int(num_fmt_str)
                        if num_fmt_id in _BUILTIN_DATE_NUMFMTS or num_fmt_id in custom_date_fmts:
                            date_xf_indices.add(xf_idx)
                    xf_idx += 1
            break
    return date_xf_indices


def _excel_serial_to_date_or_dt(serial: float, date1904: bool) -> date | datetime:
    epoch = _EPOCH_1904 if date1904 else _EPOCH_1900
    total_ms = round(serial * 86_400_000)
    dt = epoch + timedelta(milliseconds=total_ms)
    if dt.hour == 0 and dt.minute == 0 and dt.second == 0 and dt.microsecond == 0:
        return dt.date()
    return dt


def _extract_inline_string(body: str) -> str:
    is_match = _IS_TAG_RE.search(body)
    if is_match is None:
        return ""
    inner = _RPH_TAG_RE.sub("", is_match.group(1))
    return "".join(unescape(m.group(1)) for m in _T_TAG_RE.finditer(inner))


def _decode_cell(
    attrs: str,
    body: str | None,
    shared_strings: list[str],
    date_styles: set[int],
    date1904: bool,
) -> object | None:
    if body is None:
        return None

    t_match = _ATTR_T_RE.search(attrs)
    cell_type = t_match.group(1) if t_match else "n"

    if cell_type == "inlineStr":
        return _extract_inline_string(body)

    v_match = _V_TAG_RE.search(body)
    if v_match is None:
        return None
    raw_v = v_match.group(1)
    if raw_v == "":
        return None

    if cell_type == "s":
        try:
            idx = int(raw_v)
            return shared_strings[idx]
        except (ValueError, IndexError) as exc:
            raise StreamingUnsupportedError(f"Invalid shared string index {raw_v!r}") from exc

    if cell_type in {"str", "e"}:
        return unescape(raw_v)

    if cell_type == "b":
        return raw_v in {"1", "true", "True"}

    if cell_type == "n":
        try:
            num = float(raw_v)
        except ValueError as exc:
            raise StreamingUnsupportedError(f"Invalid numeric cell value {raw_v!r}") from exc

        s_match = _ATTR_S_RE.search(attrs)
        if s_match is not None and int(s_match.group(1)) in date_styles:
            try:
                return _excel_serial_to_date_or_dt(num, date1904)
            except OverflowError, ValueError:
                return num
        return num

    raise StreamingUnsupportedError(f"Unsupported cell type {cell_type!r}")


def _iter_row_xml_chunks(member: IO[bytes]) -> Iterator[str]:
    """Yield complete `<row ...>...</row>` (or `<row .../>`) XML strings from a stream."""
    buf = b""
    while True:
        chunk = member.read(_CHUNK_SIZE)
        if chunk:
            buf += chunk
            if len(buf) > _MAX_ROW_BUFFER_BYTES:
                raise StreamingUnsupportedError("Row XML buffer exceeded 64 MiB safety cap.")

        pos = 0
        while True:
            start_m = _ROW_START_RE.search(buf, pos)
            if start_m is None:
                # Keep trailing bytes in case '<row' is split across chunks
                if pos > 0:
                    buf = buf[pos:]
                elif len(buf) > 1024 and b"<row" not in buf[-1024:]:
                    buf = buf[-1024:]
                break

            tag_bytes = start_m.group(0)
            if tag_bytes.endswith(b"/>"):
                yield tag_bytes.decode("utf-8")
                pos = start_m.end()
                continue

            end_idx = buf.find(_ROW_END_TAG, start_m.end())
            if end_idx == -1:
                buf = buf[start_m.start() :]
                pos = 0
                break

            row_end = end_idx + len(_ROW_END_TAG)
            yield buf[start_m.start() : row_end].decode("utf-8")
            pos = row_end

        if not chunk:
            break


def _parse_all_cells_in_row(
    row_xml: str,
    shared_strings: list[str],
    date_styles: set[int],
    date1904: bool,
) -> dict[str, object | None]:
    cells: dict[str, object | None] = {}
    for m in _CELL_TAG_RE.finditer(row_xml):
        attrs = m.group(1)
        body = m.group(2)
        r_match = _ATTR_R_RE.search(attrs)
        if r_match is None:
            raise StreamingUnsupportedError("Cell missing 'r' coordinate attribute.")
        col_letters = r_match.group(1)
        cells[col_letters] = _decode_cell(attrs, body, shared_strings, date_styles, date1904)
    return cells


def stream_columns(
    path: str,
    sheet_name: str,
    header_names: Sequence[str],
    *,
    normalise_header: Callable[[str], str],
) -> tuple[list[str], Iterator[tuple[object | None, ...]]]:
    """Stream selected columns from an .xlsx worksheet.

    Returns:
        (missing_headers, row_iterator) where each yielded tuple matches
        the order of `header_names`. If any headers are missing, `row_iterator`
        is empty.
    """
    try:
        zf = zipfile.ZipFile(path, "r")
    except Exception as exc:
        raise StreamingUnsupportedError(f"Cannot open zip {path}: {exc}") from exc

    member: IO[bytes] | None = None
    try:
        sheets, date1904 = _resolve_workbook_sheets(zf)
        sheet_map = dict(sheets)
        if sheet_name not in sheet_map:
            raise StreamingUnsupportedError(f"Sheet {sheet_name!r} not found.")
        member_path = sheet_map[sheet_name]
        if member_path not in zf.namelist():
            raise StreamingUnsupportedError(f"Worksheet XML {member_path!r} missing.")

        shared_strings = _load_shared_strings(zf)
        date_styles = _load_date_style_indices(zf)
        member = zf.open(member_path, "r")
        row_iter = _iter_row_xml_chunks(member)

        try:
            header_xml = next(row_iter)
        except StopIteration:
            member.close()
            zf.close()
            return list(header_names), iter(())

        header_cells = _parse_all_cells_in_row(header_xml, shared_strings, date_styles, date1904)
        norm_to_col: dict[str, str] = {}
        sorted_cols = sorted(header_cells.keys(), key=col_letters_to_index)
        for col_letters in sorted_cols:
            raw_val = header_cells[col_letters]
            if raw_val is None:
                continue
            norm = normalise_header(str(raw_val))
            if norm and norm not in norm_to_col:
                norm_to_col[norm] = col_letters

        missing: list[str] = []
        target_cols: list[str] = []
        for expected in header_names:
            norm_exp = normalise_header(expected)
            if norm_exp in norm_to_col:
                target_cols.append(norm_to_col[norm_exp])
            else:
                missing.append(expected)

        if missing:
            member.close()
            zf.close()
            return missing, iter(())

        wanted_pattern = "|".join(re.escape(c) for c in set(target_cols))
        wanted_cell_re = re.compile(
            rf'<c\b([^>]*\br="(?:{wanted_pattern})\d+"[^>]*?)(?:/>|>(.*?)</c>)',
            re.DOTALL,
        )
        col_to_pos: dict[str, int] = {c: i for i, c in enumerate(target_cols)}
        num_cols = len(target_cols)

        def _row_generator() -> Iterator[tuple[object | None, ...]]:
            empty_row: tuple[object | None, ...] = (None,) * num_cols
            header_r_m = _ROW_R_ATTR_RE.search(header_xml)
            prev_row_num = int(header_r_m.group(1)) if header_r_m else 1
            try:
                for row_xml in row_iter:
                    r_num_m = _ROW_R_ATTR_RE.search(row_xml)
                    if r_num_m is not None:
                        cur_row_num = int(r_num_m.group(1))
                        while prev_row_num + 1 < cur_row_num:
                            yield empty_row
                            prev_row_num += 1
                        prev_row_num = cur_row_num
                    else:
                        prev_row_num += 1
                    row_vals: list[object | None] = [None] * num_cols
                    for m in wanted_cell_re.finditer(row_xml):
                        attrs = m.group(1)
                        body = m.group(2)
                        r_match = _ATTR_R_RE.search(attrs)
                        if r_match is None:
                            continue
                        pos = col_to_pos.get(r_match.group(1))
                        if pos is not None:
                            row_vals[pos] = _decode_cell(
                                attrs, body, shared_strings, date_styles, date1904
                            )
                    yield tuple(row_vals)
            finally:
                if member is not None:
                    member.close()
                zf.close()

        return [], _row_generator()
    except Exception:
        if member is not None:
            member.close()
        zf.close()
        raise
