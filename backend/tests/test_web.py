"""Integration and security tests for the FastAPI web UI."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
from tests.fixtures import generate_synthetic_workbooks

from billability.api.app import create_app
from billability.config.schema import AppSettings

_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _make_client(tmp_path: Path) -> tuple[TestClient, Path]:
    audit_path = tmp_path / "audit.jsonl"
    settings = AppSettings(audit_log_path=audit_path)
    app = create_app(settings)
    return TestClient(app), audit_path


def test_health_and_security_headers(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    assert "default-src 'self'" in resp.headers["Content-Security-Policy"]
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["Referrer-Policy"] == "no-referrer"


def test_csrf_required_on_upload(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    rqo_path, mcr_path = generate_synthetic_workbooks(tmp_path)
    with rqo_path.open("rb") as f1, mcr_path.open("rb") as f2:
        resp = client.post(
            "/check",
            data={"csrf_token": "invalid"},
            files={
                "rqo_file": (
                    "rqo.xlsx",
                    f1,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ),
                "mcr_file": (
                    "mcr.xlsx",
                    f2,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ),
            },
        )
    assert resp.status_code == 403


def test_end_to_end_upload_results_filters_download_and_audit(tmp_path: Path) -> None:
    client, audit_path = _make_client(tmp_path)
    rqo_path, mcr_path = generate_synthetic_workbooks(tmp_path)

    home = client.get("/")
    assert home.status_code == 200
    csrf_cookie = client.cookies.get("billability_csrf")
    assert csrf_cookie is not None

    with rqo_path.open("rb") as f1, mcr_path.open("rb") as f2:
        post_resp = client.post(
            "/check",
            data={
                "csrf_token": csrf_cookie,
                "ruleset_name": "default_ruleset.yaml",
                "reference_date_str": "2026-12-13",
            },
            files={
                "rqo_file": (
                    "rqo.xlsx",
                    f1,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ),
                "mcr_file": (
                    "mcr.xlsx",
                    f2,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ),
            },
            follow_redirects=False,
        )
    assert post_resp.status_code == 303
    results_url = post_resp.headers["location"]
    assert results_url.startswith("/results/")

    res_page = client.get(results_url)
    assert res_page.status_code == 200
    assert res_page.headers["Cache-Control"] == "no-store"
    assert "RQONE00000001" in res_page.text

    # Query-param filters & views
    assert client.get(f"{results_url}?verdict=NOT_OK").status_code == 200
    assert client.get(f"{results_url}?view=bms").status_code == 200
    assert client.get(f"{results_url}?view=dq").status_code == 200

    # Download Results matches exact results page tables
    assert "Download Results" in res_page.text
    dl_res = client.get(f"{results_url}/download-results")
    assert dl_res.status_code == 200
    assert dl_res.content[:2] == b"PK"
    import io

    import openpyxl

    wb_res = openpyxl.load_workbook(io.BytesIO(dl_res.content), read_only=True)
    assert wb_res.sheetnames == ["Work Items", "BM Rollup", "Data Quality"]
    ws_wis = list(wb_res["Work Items"].iter_rows(values_only=True))
    assert ws_wis[0][0] == "WI ID"
    assert ws_wis[0][-1] == "Comments"
    assert any(r[5] in {"✓ OK", "✗ NOT OK"} or r[4] in {"✓ OK", "✗ NOT OK"} for r in ws_wis[1:])

    # Download report once, second attempt is 404
    dl = client.get(f"{results_url}/download")
    assert dl.status_code == 200
    assert dl.content[:2] == b"PK"
    dl2 = client.get(f"{results_url}/download")
    assert dl2.status_code == 404

    # Audit log must contain metadata only, never BM numbers or personal names
    audit_text = audit_path.read_text(encoding="utf-8")
    assert "BM-00101099_003" not in audit_text
    assert "Alice Smith" not in audit_text
    assert "RQONE00000001" not in audit_text
    record = json.loads(audit_text.strip().splitlines()[0])
    assert record["total_wis"] == 5

    # Different session cannot view the run
    other_client = TestClient(client.app)
    assert other_client.get(results_url).status_code == 404


def test_upload_invalid_file_shows_friendly_error(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    client.get("/")
    csrf_cookie = client.cookies.get("billability_csrf") or ""
    bad_file = tmp_path / "bad.xlsm"
    bad_file.write_bytes(b"PK\x03\x04bad")
    _, mcr_path = generate_synthetic_workbooks(tmp_path)

    with bad_file.open("rb") as f1, mcr_path.open("rb") as f2:
        resp = client.post(
            "/check",
            data={"csrf_token": csrf_cookie},
            files={
                "rqo_file": ("bad.xlsm", f1, "application/octet-stream"),
                "mcr_file": ("mcr.xlsx", f2, "application/octet-stream"),
            },
        )
    assert resp.status_code == 400
    assert "Validation Error" in resp.text
