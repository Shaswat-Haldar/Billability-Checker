# Billability Checker (BM Number Validation Tool)

A privacy-first, stateless, one-click validation tool that checks whether work items in an **RQO export** are billable against an **MCR plan**, returning `OK` / `NOT OK` per work item and per BM Number with deterministic, human-readable comments.

## Project Structure

```text
.
├── backend/
│   ├── config/          # YAML rulesets (default_ruleset.yaml) & holiday templates
│   ├── src/billability/ # FastAPI app, ingestion, validation, rules, engine, reporting, CLI
│   ├── tests/           # Unit, property, integration, security, and benchmark tests
│   ├── Dockerfile       # Non-root production container
│   ├── pyproject.toml   # Project metadata & dependencies
│   └── uv.lock          # Locked dependencies
├── frontend/
│   ├── static/css/      # WCAG 2.1 AA stylesheet (light/dark mode, print)
│   └── templates/       # Jinja2 HTML templates (no inline JS/CSS)
├── README.md
└── SECURITY.md
```

## 5-Minute Quick Start

### Prerequisites
- Python **3.14.7** (`>=3.14,<3.15`)
- `uv` (recommended) or `pip`

### Install
```powershell
cd backend
uv sync --python 3.14.7
```

### Run the Web UI
```powershell
cd backend
uv run uvicorn billability.api.app:app --host 127.0.0.1 --port 8000
```
Open `http://127.0.0.1:8000` in your browser, upload the RQO and MCR workbooks, optionally pick a ruleset and reference date, and click **Run Billability Check**.

### Run via CLI
```powershell
cd backend
uv run python -m billability run `
  --rqo path/to/rqo.xlsx `
  --mcr path/to/mcr.xlsx `
  --ruleset config/default_ruleset.yaml `
  --reference-date 2026-12-13 `
  --out report.xlsx `
  --fail-on-not-ok
```
Exit codes: `0` = success, `1` = `NOT OK` items found (with `--fail-on-not-ok`), `2` = configuration or data validation error.

## Fresh Start from `billability-checker-deploy.zip`

The deployment archive (`billability-checker-deploy.zip`) contains only the runtime files (`backend/src/`, `backend/config/`, `backend/pyproject.toml`, `backend/uv.lock`, `backend/Dockerfile`, and `frontend/`). It excludes `.venv/`, `backend/tests/`, caches, logs, and markdown docs.

To run from a freshly extracted zip:

```powershell
# 1. Extract the archive and enter backend/
Expand-Archive -Path billability-checker-deploy.zip -DestinationPath billability-checker
cd billability-checker/backend

# 2. Create the virtual environment and install dependencies
uv sync --python 3.14.7 --no-dev

# 3. Start the Web UI
uv run uvicorn billability.api.app:app --host 127.0.0.1 --port 8000
```

> **Note:** `backend/tests/` is excluded from the deployment zip. To run the test suite and quality gates, clone the full repository instead.

## Ruleset Authoring Guide

Rules are configured in YAML (`backend/config/default_ruleset.yaml`) and validated strictly by Pydantic (`extra="forbid"`, cycle detection, unique IDs).

To add a new rule:
1. Create a subclass of `Rule` in `backend/src/billability/rules/` decorated with `@register_rule` and a unique `rule_type` string.
2. Import it in `backend/src/billability/rules/__init__.py`.
3. Add a rule entry under `rules:` in your YAML ruleset with `id`, `type`, `severity` (`error` or `warning`), optional `depends_on`, and `params`.

## Quality Gates
```powershell
cd backend
uv run ruff check .
uv run ruff format --check .
uv run mypy --strict src
uv run pytest -q --cov=src --cov-fail-under=85
uv run bandit -r src -ll
uv run pip-audit --vulnerability-service osv
```

## Deployment (Render)

Because the FastAPI backend serves the Jinja2 templates and static CSS from `frontend/` directly, both `backend/` and `frontend/` are deployed together from a single repository using `backend/Dockerfile`:

1. Push the repository to GitHub (`.gitignore` excludes `.venv/`, caches, `logs/`, and `.xlsx` files).
2. On Render, create a **New Web Service** connected to the repository with:
   - **Runtime:** `Docker`
   - **Dockerfile Path:** `backend/Dockerfile`
   - **Docker Build Context Directory:** `.` (repository root)
3. Ensure `backend/Dockerfile` binds to `0.0.0.0` and respects Render's `PORT` environment variable (e.g., `CMD ["sh", "-c", "uvicorn billability.api.app:app --host 0.0.0.0 --port ${PORT:-8000}"]`).
4. **Render free-tier notes:** The free tier has 512 MB RAM, spins down after inactivity (causing a cold start on the next request), and uses a shared/small CPU so the first MCR upload can take longer. Keep **one uvicorn worker only** (do not add `--workers`) and `MALLOC_ARENA_MAX=2`.

## Known Limitations

- The in-memory document cache (`InMemoryDocumentCache`) stores a **filtered** MCR containing only the BM numbers present in the RQO it was first loaded with. Uploading a different RQO against a cached MCR requires re-uploading the MCR workbook.

## Troubleshooting
- **Missing or unexpected columns:** Verify `schema_mapping` in `backend/config/default_ruleset.yaml` matches your workbook headers (trimmed, case-insensitive).
- **`.xlsm` or magic-byte errors:** Re-save the workbook as standard `.xlsx` without macros or external links.
- **Stale MCR snapshot warning:** Adjust `output.stale_after_days` in YAML or supply a newer MCR plan export.
