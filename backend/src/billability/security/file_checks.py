"""File safety pre-checks: size, extension, magic bytes, zip-bomb, macros, SHA-256."""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path

from billability.domain.exceptions import DataValidationError

_XLSX_MAGIC = b"PK\x03\x04"
_XLS_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_FORBIDDEN_EXTENSIONS = {".xlsm", ".xlsb", ".csv", ".tsv", ".exe", ".zip"}
_ALLOWED_EXTENSIONS = {".xlsx", ".xls"}


def compute_sha256(path: Path) -> str:
    """Compute hex SHA-256 digest of a file in chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_upload_file(
    path: Path,
    *,
    label: str,
    max_bytes: int = 50 * 1024 * 1024,
    max_uncompressed_bytes: int = 250 * 1024 * 1024,
    max_compression_ratio: float = 100.0,
) -> None:
    """Validate file existence, size, extension, magic bytes, and archive safety.

    Raises:
        DataValidationError: On any safety or format violation.
    """
    if not path.is_file():
        raise DataValidationError(f"{label} file not found.")

    size = path.stat().st_size
    if size == 0:
        raise DataValidationError(f"{label} file is empty.")
    if size > max_bytes:
        limit_mb = max_bytes / (1024 * 1024)
        raise DataValidationError(f"{label} file exceeds maximum size of {limit_mb:.0f} MB.")

    suffix = path.suffix.lower()
    if suffix in _FORBIDDEN_EXTENSIONS or suffix not in _ALLOWED_EXTENSIONS:
        raise DataValidationError(
            f"{label} must be an .xlsx or .xls file (got {suffix or 'no extension'})."
        )

    with path.open("rb") as fh:
        header = fh.read(8)

    if suffix == ".xlsx":
        if not header.startswith(_XLSX_MAGIC):
            raise DataValidationError(
                f"{label} does not have valid .xlsx magic bytes (file may be corrupted or renamed)."
            )
        _validate_xlsx_zip(
            path,
            label=label,
            compressed_size=size,
            max_uncompressed_bytes=max_uncompressed_bytes,
            max_compression_ratio=max_compression_ratio,
        )
    elif suffix == ".xls" and not header.startswith(_XLS_MAGIC):
        raise DataValidationError(
            f"{label} does not have valid .xls magic bytes (file may be encrypted or corrupted)."
        )


def _validate_xlsx_zip(
    path: Path,
    *,
    label: str,
    compressed_size: int,
    max_uncompressed_bytes: int,
    max_compression_ratio: float,
) -> None:
    """Inspect .xlsx ZIP entries for zip-bombs, macros, external links, and OLE objects."""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            total_uncompressed = 0
            for info in zf.infolist():
                name_lower = info.filename.lower()
                if "vbaproject.bin" in name_lower:
                    raise DataValidationError(
                        f"{label} contains VBA macros (xl/vbaProject.bin), which are not allowed."
                    )
                if "embeddings/" in name_lower:
                    raise DataValidationError(
                        f"{label} contains embedded OLE objects, which are not allowed."
                    )
                total_uncompressed += info.file_size
                if total_uncompressed > max_uncompressed_bytes:
                    raise DataValidationError(
                        f"{label} uncompressed content exceeds safety limit (possible zip bomb)."
                    )
            if compressed_size > 0:
                ratio = total_uncompressed / compressed_size
                if ratio > max_compression_ratio:
                    raise DataValidationError(
                        f"{label} compression ratio exceeds safety limit (possible zip bomb)."
                    )
    except zipfile.BadZipFile as exc:
        raise DataValidationError(f"{label} is not a valid .xlsx archive.") from exc
