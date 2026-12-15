"""FastAPI application with strict security headers, CSRF, rate limiting, and SSR."""

from __future__ import annotations

import gc
import hmac
import secrets
import time
from collections import defaultdict
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated

import anyio
from fastapi import Depends, FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from billability.api.audit import write_audit_record
from billability.api.auth import get_current_user
from billability.config.loader import load_ruleset
from billability.config.schema import AppSettings
from billability.domain.exceptions import BillabilityError
from billability.domain.models import RuleStatus, Verdict, WIVerdict
from billability.engine.pipeline import load_holidays_csv, run_evaluation
from billability.ingestion.readers import load_mcr_workbook, load_rqo_workbook
from billability.reporting.excel_writer import write_excel_report, write_results_excel
from billability.security.file_checks import compute_sha256, validate_upload_file
from billability.security.logging_filter import configure_logging
from billability.security.temp_manager import (
    CachedDocument,
    InMemoryDocumentCache,
    InMemoryRunStore,
    request_temp_dir,
)

_REPO_ROOT = Path(__file__).resolve().parents[4]
_PROJECT_ROOT = _REPO_ROOT if (_REPO_ROOT / "frontend").exists() else Path.cwd()
_BACKEND_DIR = _PROJECT_ROOT / "backend"
_TEMPLATES_DIR = _PROJECT_ROOT / "frontend" / "templates"
_STATIC_DIR = _PROJECT_ROOT / "frontend" / "static"
_CONFIG_DIR = (
    _BACKEND_DIR / "config" if (_BACKEND_DIR / "config").exists() else _PROJECT_ROOT / "config"
)

_SESSION_COOKIE = "billability_sid"
_CSRF_COOKIE = "billability_csrf"
_THEME_COOKIE = "billability_theme"

_CSP_HEADER = (
    "default-src 'self'; "
    "style-src 'self'; "
    "script-src 'self'; "
    "img-src 'self' data:; "
    "frame-ancestors 'none'; "
    "form-action 'self'"
)


def _list_rulesets() -> list[str]:
    if not _CONFIG_DIR.is_dir():
        return ["default_ruleset.yaml"]
    files = sorted(p.name for p in _CONFIG_DIR.glob("*.yaml"))
    return files or ["default_ruleset.yaml"]


def _wi_rule_chips(wv: WIVerdict, rule_ids: list[str]) -> list[tuple[str, str]]:
    """Return compact (rule_id, status_str) pairs for display."""
    chips: list[tuple[str, str]] = []
    for rid in rule_ids:
        matching = [o for o in wv.outcomes if o.rule_id == rid]
        if not matching:
            chips.append((rid, RuleStatus.NA.value))
            continue
        statuses = [o.status for o in matching]
        if RuleStatus.ERROR in statuses:
            chips.append((rid, RuleStatus.ERROR.value))
        elif RuleStatus.FAIL in statuses:
            chips.append((rid, RuleStatus.FAIL.value))
        elif any(o.warnings for o in matching) or RuleStatus.WARN in statuses:
            chips.append((rid, RuleStatus.WARN.value))
        elif RuleStatus.PASS in statuses:
            chips.append((rid, RuleStatus.PASS.value))
        elif RuleStatus.SKIPPED in statuses:
            chips.append((rid, RuleStatus.SKIPPED.value))
        else:
            chips.append((rid, RuleStatus.NA.value))
    return chips


def create_app(settings: AppSettings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    configure_logging()
    cfg = settings or AppSettings()

    app = FastAPI(title="Billability Checker", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = cfg
    app.state.run_store = InMemoryRunStore(ttl_seconds=cfg.report_ttl_seconds)
    app.state.doc_cache = InMemoryDocumentCache()
    app.state.rate_buckets = defaultdict(list)

    templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
    if _STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
        response: Response = await call_next(request)
        response.headers["Content-Security-Policy"] = _CSP_HEADER
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path == "/" or request.url.path.startswith("/results"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health")
    async def health() -> JSONResponse:
        return JSONResponse({"status": "ok"})

    @app.get("/theme")
    def set_theme(request: Request, mode: str = "dark") -> RedirectResponse:
        chosen = mode if mode in {"light", "dark"} else "dark"
        referer = request.headers.get("referer", "/")
        target = (
            referer
            if referer.startswith("/") or "127.0.0.1" in referer or "localhost" in referer
            else "/"
        )
        resp = RedirectResponse(url=target, status_code=303)
        resp.set_cookie(_THEME_COOKIE, chosen, httponly=True, samesite="lax")
        return resp

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request) -> HTMLResponse:
        sid = request.cookies.get(_SESSION_COOKIE) or secrets.token_hex(16)
        csrf_token = request.cookies.get(_CSRF_COOKIE) or secrets.token_hex(32)
        theme = request.cookies.get(_THEME_COOKIE, "")
        resp = templates.TemplateResponse(
            request,
            "index.html",
            {
                "csrf_token": csrf_token,
                "rulesets": _list_rulesets(),
                "today": date.today().isoformat(),
                "theme": theme,
                "cached_rqo": app.state.doc_cache.get(sid, "rqo"),
                "cached_mcr": app.state.doc_cache.get(sid, "mcr"),
            },
        )
        resp.set_cookie(_SESSION_COOKIE, sid, httponly=True, samesite="lax")
        resp.set_cookie(_CSRF_COOKIE, csrf_token, httponly=True, samesite="lax")
        return resp

    @app.post("/cache/clear", response_model=None)
    def clear_cache(
        request: Request,
        csrf_token: Annotated[str, Form(...)],
    ) -> Response:
        cookie_csrf = request.cookies.get(_CSRF_COOKIE, "")
        sid = request.cookies.get(_SESSION_COOKIE, "")
        if not cookie_csrf or not sid or not hmac.compare_digest(cookie_csrf, csrf_token):
            return templates.TemplateResponse(
                request,
                "error.html",
                {
                    "title": "Security Check Failed",
                    "message": "Invalid or missing CSRF token.",
                    "theme": request.cookies.get(_THEME_COOKIE, ""),
                },
                status_code=403,
            )
        app.state.doc_cache.clear(sid)
        return RedirectResponse(url="/", status_code=303)

    @app.post("/check", response_model=None)
    async def run_check(
        request: Request,
        csrf_token: Annotated[str, Form(...)],
        rqo_file: Annotated[UploadFile | None, File()] = None,
        mcr_file: Annotated[UploadFile | None, File()] = None,
        ruleset_name: Annotated[str, Form()] = "default_ruleset.yaml",
        reference_date_str: Annotated[str, Form()] = "",
        user: str = Depends(get_current_user),
    ) -> Response:
        # 1. CSRF check
        cookie_csrf = request.cookies.get(_CSRF_COOKIE, "")
        sid = request.cookies.get(_SESSION_COOKIE, "")
        if not cookie_csrf or not sid or not hmac.compare_digest(cookie_csrf, csrf_token):
            return templates.TemplateResponse(
                request,
                "error.html",
                {
                    "title": "Security Check Failed",
                    "message": (
                        "Invalid or missing CSRF token. Please reload the home page and try again."
                    ),
                },
                status_code=403,
            )

        # 2. Basic per-IP rate limiting
        client_ip = request.client.host if request.client else "unknown"
        now = time.monotonic()
        bucket: list[float] = app.state.rate_buckets[client_ip]
        bucket[:] = [ts for ts in bucket if now - ts < 60.0]
        if len(bucket) >= cfg.rate_limit_uploads_per_minute:
            return templates.TemplateResponse(
                request,
                "error.html",
                {
                    "title": "Rate Limit Exceeded",
                    "message": "Too many validation requests. Please wait a minute and try again.",
                },
                status_code=429,
            )
        bucket.append(now)

        # 3. Validate reference date and ruleset selection safely
        try:
            ref_date = (
                date.fromisoformat(reference_date_str.strip())
                if reference_date_str.strip()
                else date.today()
            )
        except ValueError:
            return templates.TemplateResponse(
                request,
                "error.html",
                {
                    "title": "Invalid Reference Date",
                    "message": "Reference date must be in YYYY-MM-DD format.",
                },
                status_code=400,
            )

        safe_ruleset_name = Path(ruleset_name).name
        ruleset_path = (_CONFIG_DIR / safe_ruleset_name).resolve()
        if not str(ruleset_path).startswith(str(_CONFIG_DIR.resolve())):
            ruleset_path = cfg.default_ruleset_path

        # 4. Resolve RQO & MCR (new upload or cached in memory)
        has_new_rqo = rqo_file is not None and bool(rqo_file.filename)
        has_new_mcr = mcr_file is not None and bool(mcr_file.filename)
        cached_rqo = app.state.doc_cache.get(sid, "rqo")
        cached_mcr = app.state.doc_cache.get(sid, "mcr")

        if not has_new_rqo and cached_rqo is None:
            return templates.TemplateResponse(
                request,
                "error.html",
                {
                    "title": "Missing RQO File",
                    "message": "Please upload an RQO export workbook.",
                    "theme": request.cookies.get(_THEME_COOKIE, ""),
                },
                status_code=400,
            )
        if not has_new_mcr and cached_mcr is None:
            return templates.TemplateResponse(
                request,
                "error.html",
                {
                    "title": "Missing MCR File",
                    "message": "Please upload an MCR plan workbook.",
                    "theme": request.cookies.get(_THEME_COOKIE, ""),
                },
                status_code=400,
            )

        with request_temp_dir() as tmp_dir:
            report_tmp = tmp_dir / f"{secrets.token_hex(8)}.xlsx"

            try:
                ruleset = load_ruleset(ruleset_path)

                if has_new_rqo:
                    assert rqo_file is not None
                    rqo_ext = Path(rqo_file.filename or "rqo.xlsx").suffix.lower() or ".xlsx"
                    rqo_tmp = tmp_dir / f"{secrets.token_hex(8)}{rqo_ext}"
                    await _save_upload_limited(rqo_file, rqo_tmp, cfg.max_upload_bytes, "RQO")
                    validate_upload_file(
                        rqo_tmp,
                        label="RQO",
                        max_bytes=cfg.max_upload_bytes,
                        max_uncompressed_bytes=cfg.max_uncompressed_bytes,
                        max_compression_ratio=cfg.max_compression_ratio,
                    )
                    rqo_sha = compute_sha256(rqo_tmp)
                    rqo_res = await anyio.to_thread.run_sync(
                        lambda: load_rqo_workbook(
                            rqo_tmp,
                            ruleset.schema_mapping.rqo,
                            bm_pattern=ruleset.bm_pattern,
                            max_rows=cfg.max_rows,
                        )
                    )
                    rqo_name = Path(rqo_file.filename or "rqo.xlsx").name
                    app.state.doc_cache.put(
                        sid,
                        "rqo",
                        CachedDocument(
                            filename=rqo_name,
                            sha256=rqo_sha,
                            ingested_at=datetime.now(UTC),
                            summary=f"{len(rqo_res.work_items)} WIs, {len(rqo_res.bm_set)} BMs",
                            payload=rqo_res,
                        ),
                    )
                else:
                    assert cached_rqo is not None
                    rqo_res = cached_rqo.payload
                    rqo_sha = cached_rqo.sha256
                    rqo_name = cached_rqo.filename

                if has_new_mcr:
                    assert mcr_file is not None
                    mcr_ext = Path(mcr_file.filename or "mcr.xlsx").suffix.lower() or ".xlsx"
                    mcr_tmp = tmp_dir / f"{secrets.token_hex(8)}{mcr_ext}"
                    await _save_upload_limited(mcr_file, mcr_tmp, cfg.max_upload_bytes, "MCR")
                    validate_upload_file(
                        mcr_tmp,
                        label="MCR",
                        max_bytes=cfg.max_upload_bytes,
                        max_uncompressed_bytes=cfg.max_uncompressed_bytes,
                        max_compression_ratio=cfg.max_compression_ratio,
                    )
                    mcr_sha = compute_sha256(mcr_tmp)
                    mcr_res = await anyio.to_thread.run_sync(
                        lambda: load_mcr_workbook(
                            mcr_tmp,
                            ruleset.schema_mapping.mcr,
                            rqo_bm_set=rqo_res.bm_set,
                            required_rg_ids=ruleset.reference_data.required_rg_ids,
                            reference_date=ref_date,
                            stale_after_days=ruleset.output.stale_after_days,
                            max_rows=cfg.max_rows,
                        )
                    )
                    mcr_name = Path(mcr_file.filename or "mcr.xlsx").name
                    app.state.doc_cache.put(
                        sid,
                        "mcr",
                        CachedDocument(
                            filename=mcr_name,
                            sha256=mcr_sha,
                            ingested_at=datetime.now(UTC),
                            summary=f"{mcr_res.total_rows:,} rows, {mcr_res.distinct_mcr_ids:,} IDs",
                            payload=mcr_res,
                        ),
                    )
                else:
                    assert cached_mcr is not None
                    mcr_res = cached_mcr.payload
                    mcr_sha = cached_mcr.sha256
                    mcr_name = cached_mcr.filename

                holidays = load_holidays_csv(cfg.holidays_file)
                result = await anyio.to_thread.run_sync(
                    lambda: run_evaluation(
                        ruleset=ruleset,
                        work_items=rqo_res.work_items,
                        bm_records=mcr_res.bm_records,
                        reference_date=ref_date,
                        rqo_filename=rqo_name,
                        rqo_sha256=rqo_sha,
                        mcr_filename=mcr_name,
                        mcr_sha256=mcr_sha,
                        mcr_row_count=mcr_res.total_rows,
                        mcr_distinct_ids=mcr_res.distinct_mcr_ids,
                        data_quality_findings=rqo_res.findings + mcr_res.findings,
                        holidays=holidays,
                        user=user,
                    )
                )

                await anyio.to_thread.run_sync(write_excel_report, result, ruleset, report_tmp)
                report_bytes = report_tmp.read_bytes()

                app.state.run_store.put(
                    run_id=result.metadata.run_id,
                    result=result,
                    ruleset=ruleset,
                    session_id=sid,
                    report_bytes=report_bytes,
                )
                write_audit_record(cfg.audit_log_path, result.metadata)
                await anyio.to_thread.run_sync(gc.collect)
            except BillabilityError as exc:
                return templates.TemplateResponse(
                    request,
                    "error.html",
                    {
                        "title": "Validation Error",
                        "message": str(exc),
                    },
                    status_code=400,
                )

        return RedirectResponse(url=f"/results/{result.metadata.run_id}", status_code=303)

    @app.get("/results/{run_id}", response_class=HTMLResponse)
    def view_results(
        request: Request,
        run_id: str,
        verdict: str = "ALL",
        rule: str = "",
        wi_type: str = "",
        view: str = "wis",
    ) -> HTMLResponse:
        sid = request.cookies.get(_SESSION_COOKIE, "")
        stored = app.state.run_store.get(run_id, sid)
        if stored is None:
            return templates.TemplateResponse(
                request,
                "error.html",
                {
                    "title": "Result Not Found or Expired",
                    "message": "This validation run has expired or belongs to another session.",
                },
                status_code=404,
            )

        res = stored.result
        ruleset = stored.ruleset
        enabled_rule_ids = [r.id for r in ruleset.rules if r.enabled]
        all_types = sorted({wv.work_item.wi_type for wv in res.wi_verdicts if wv.work_item.wi_type})

        filtered_wis: list[WIVerdict] = []
        for wv in res.wi_verdicts:
            if verdict == "OK" and wv.verdict != Verdict.OK:
                continue
            if verdict == "NOT_OK" and wv.verdict != Verdict.NOT_OK:
                continue
            if rule and rule not in wv.failed_rules:
                continue
            if wi_type and wv.work_item.wi_type != wi_type:
                continue
            filtered_wis.append(wv)

        wi_rows = [
            {
                "wv": wv,
                "chips": _wi_rule_chips(wv, enabled_rule_ids),
            }
            for wv in filtered_wis
        ]

        top_failing_rules = sorted(res.rule_failure_counts.items(), key=lambda kv: (-kv[1], kv[0]))

        return templates.TemplateResponse(
            request,
            "results.html",
            {
                "result": res,
                "ruleset": ruleset,
                "wi_rows": wi_rows,
                "enabled_rule_ids": enabled_rule_ids,
                "all_types": all_types,
                "top_failing_rules": top_failing_rules,
                "filter_verdict": verdict,
                "filter_rule": rule,
                "filter_type": wi_type,
                "active_view": view,
                "report_available": stored.report_bytes is not None,
                "theme": request.cookies.get(_THEME_COOKIE, ""),
            },
        )

    @app.get("/results/{run_id}/search", response_class=HTMLResponse)
    def search_results(
        request: Request,
        run_id: str,
        bm: str = "",
    ) -> HTMLResponse:
        sid = request.cookies.get(_SESSION_COOKIE, "")
        stored = app.state.run_store.get(run_id, sid)
        if stored is None:
            return templates.TemplateResponse(
                request,
                "error.html",
                {
                    "title": "Result Not Found or Expired",
                    "message": "This validation run has expired or belongs to another session.",
                    "theme": request.cookies.get(_THEME_COOKIE, ""),
                },
                status_code=404,
            )

        bm_query = bm.strip().upper()
        res = stored.result
        ruleset = stored.ruleset
        enabled_rule_ids = [r.id for r in ruleset.rules if r.enabled]

        bm_verdict = None
        wi_rows: list[dict[str, object]] = []
        if bm_query:
            for bv in res.bm_verdicts:
                if bv.bm_number.upper() == bm_query:
                    bm_verdict = bv
                    break
            for wv in res.wi_verdicts:
                if bm_query in {b.upper() for b in wv.work_item.bm_numbers} or (
                    bm_query in wv.work_item.raw_bm_cell.upper()
                ):
                    wi_rows.append(
                        {
                            "wv": wv,
                            "chips": _wi_rule_chips(wv, enabled_rule_ids),
                        }
                    )

        return templates.TemplateResponse(
            request,
            "search.html",
            {
                "run_id": run_id,
                "bm_query": bm_query,
                "bm_verdict": bm_verdict,
                "wi_rows": wi_rows,
                "include_assignee": ruleset.output.include_assignee,
                "theme": request.cookies.get(_THEME_COOKIE, ""),
            },
        )

    @app.get("/results/{run_id}/download", response_model=None)
    def download_report(request: Request, run_id: str) -> Response:
        sid = request.cookies.get(_SESSION_COOKIE, "")
        data = app.state.run_store.pop_report_bytes(run_id, sid)
        if data is None:
            return templates.TemplateResponse(
                request,
                "error.html",
                {
                    "title": "Report Unavailable",
                    "message": "The Excel report has already been downloaded or has expired.",
                },
                status_code=404,
            )
        headers = {
            "Content-Disposition": f'attachment; filename="billability_report_{run_id}.xlsx"',
            "Cache-Control": "no-store",
        }
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers=headers,
        )

    @app.get("/results/{run_id}/download-results", response_model=None)
    def download_results(
        request: Request,
        run_id: str,
        view: str = "wis",
        verdict: str = "ALL",
        rule: str = "",
        wi_type: str = "",
    ) -> Response:
        sid = request.cookies.get(_SESSION_COOKIE, "")
        stored = app.state.run_store.get(run_id, sid)
        if stored is None:
            return templates.TemplateResponse(
                request,
                "error.html",
                {
                    "title": "Results Unavailable",
                    "message": "This validation run has expired or belongs to another session.",
                    "theme": request.cookies.get(_THEME_COOKIE, ""),
                },
                status_code=404,
            )
        with request_temp_dir() as tmp_dir:
            out_tmp = tmp_dir / f"{secrets.token_hex(8)}.xlsx"
            write_results_excel(
                stored.result,
                stored.ruleset,
                out_tmp,
                view=view,
                verdict=verdict,
                rule=rule,
                wi_type=wi_type,
            )
            data = out_tmp.read_bytes()
        headers = {
            "Content-Disposition": f'attachment; filename="billability_results_{run_id}.xlsx"',
            "Cache-Control": "no-store",
        }
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers=headers,
        )

    return app


async def _save_upload_limited(
    upload: UploadFile,
    dest: Path,
    max_bytes: int,
    label: str,
) -> None:
    """Stream upload to disk while enforcing max_bytes."""
    total = 0
    with dest.open("wb") as fh:
        while True:
            chunk = await upload.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                limit_mb = max_bytes / (1024 * 1024)
                raise BillabilityError(
                    f"{label} file exceeds maximum upload size of {limit_mb:.0f} MB."
                )
            fh.write(chunk)


app = create_app()
