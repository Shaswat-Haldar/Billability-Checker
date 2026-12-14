"""Security hardening tests: zip-bombs, path traversal, layer isolation, and no-socket runtime."""

from __future__ import annotations

import socket
import sys
import zipfile
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from tests.fixtures import generate_synthetic_workbooks

from billability.api.app import create_app
from billability.config.loader import load_ruleset
from billability.config.schema import AppSettings
from billability.domain.exceptions import DataValidationError
from billability.engine.pipeline import run_evaluation
from billability.ingestion.readers import load_mcr_workbook, load_rqo_workbook
from billability.reporting.excel_writer import write_excel_report
from billability.security.file_checks import validate_upload_file


def test_zip_bomb_rejected(tmp_path: Path) -> None:
    bomb = tmp_path / "bomb.xlsx"
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/sheet1.xml", b"0" * (2 * 1024 * 1024))
    with pytest.raises(DataValidationError, match=r"compression ratio|uncompressed"):
        validate_upload_file(bomb, label="RQO", max_compression_ratio=10.0)


def test_path_traversal_filename_ignored(tmp_path: Path) -> None:
    audit_path = tmp_path / "audit.jsonl"
    client = TestClient(create_app(AppSettings(audit_log_path=audit_path)))
    client.get("/")
    csrf_cookie = client.cookies.get("billability_csrf") or ""
    rqo_path, mcr_path = generate_synthetic_workbooks(tmp_path)

    with rqo_path.open("rb") as f1, mcr_path.open("rb") as f2:
        resp = client.post(
            "/check",
            data={"csrf_token": csrf_cookie},
            files={
                "rqo_file": ("../../evil.xlsx", f1, "application/octet-stream"),
                "mcr_file": ("..\\..\\evil_mcr.xlsx", f2, "application/octet-stream"),
            },
            follow_redirects=False,
        )
    assert resp.status_code == 303
    assert not (tmp_path.parent / "evil.xlsx").exists()


def test_no_network_sockets_used_at_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def blocked_socket(*args: object, **kwargs: object) -> object:
        raise RuntimeError("Network socket access is forbidden at runtime")

    monkeypatch.setattr(socket, "socket", blocked_socket)

    cfg = load_ruleset(Path("config/default_ruleset.yaml"))
    rqo_path, mcr_path = generate_synthetic_workbooks(tmp_path)
    rqo_res = load_rqo_workbook(rqo_path, cfg.schema_mapping.rqo, bm_pattern=cfg.bm_pattern)
    mcr_res = load_mcr_workbook(
        mcr_path,
        cfg.schema_mapping.mcr,
        rqo_bm_set=rqo_res.bm_set,
        required_rg_ids=cfg.reference_data.required_rg_ids,
        reference_date=date(2026, 12, 13),
    )
    res = run_evaluation(
        ruleset=cfg,
        work_items=rqo_res.work_items,
        bm_records=mcr_res.bm_records,
        reference_date=date(2026, 12, 13),
        rqo_filename=rqo_path.name,
        rqo_sha256="0" * 64,
        mcr_filename=mcr_path.name,
        mcr_sha256="0" * 64,
    )
    out = tmp_path / "out.xlsx"
    write_excel_report(res, cfg, out)
    assert out.is_file()


def test_domain_and_rules_do_not_import_fastapi() -> None:
    domain_mods = [m for m in sys.modules if m.startswith("billability.domain")]
    rules_mods = [m for m in sys.modules if m.startswith("billability.rules")]
    assert domain_mods
    assert rules_mods
    for mod_name in domain_mods + rules_mods:
        mod = sys.modules[mod_name]
        assert "fastapi" not in vars(mod)
