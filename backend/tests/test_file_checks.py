"""Unit tests for file safety pre-checks."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from tests.fixtures import generate_synthetic_workbooks

from billability.domain.exceptions import DataValidationError
from billability.security.file_checks import compute_sha256, validate_upload_file


def test_valid_xlsx_passes(tmp_path: Path) -> None:
    rqo_path, _ = generate_synthetic_workbooks(tmp_path)
    validate_upload_file(rqo_path, label="RQO")
    assert len(compute_sha256(rqo_path)) == 64


def test_reject_xlsm_extension(tmp_path: Path) -> None:
    f = tmp_path / "macro.xlsm"
    f.write_bytes(b"PK\x03\x04dummy")
    with pytest.raises(DataValidationError, match=r"\.xlsx or \.xls"):
        validate_upload_file(f, label="RQO")


def test_reject_wrong_magic_bytes(tmp_path: Path) -> None:
    f = tmp_path / "fake.xlsx"
    f.write_bytes(b"NOT_A_ZIP_FILE")
    with pytest.raises(DataValidationError, match="magic bytes"):
        validate_upload_file(f, label="RQO")


def test_reject_vba_macro_inside_xlsx(tmp_path: Path) -> None:
    f = tmp_path / "sneaky.xlsx"
    with zipfile.ZipFile(f, "w") as zf:
        zf.writestr("xl/vbaProject.bin", b"macro-bytes")
    with pytest.raises(DataValidationError, match="VBA macros"):
        validate_upload_file(f, label="RQO")


def test_reject_oversized_file(tmp_path: Path) -> None:
    rqo_path, _ = generate_synthetic_workbooks(tmp_path)
    with pytest.raises(DataValidationError, match="maximum size"):
        validate_upload_file(rqo_path, label="RQO", max_bytes=100)
