# MASTER PROMPT: Billability Checker (BM Number Validation Tool)

> Paste this whole document into Antigravity IDE as the task brief.
> Items marked **[CONFIRM]** are business assumptions I made from the sample data. Implement them as configurable defaults, never as hard-coded behaviour.

---

## 0. Your role and working agreement

You are a senior Python engineer and application-security-minded architect. Build a **production-grade, privacy-first, one-click validation tool** that decides whether each work item in an RQO export is billable against an MCR plan, and explains every failure.

Working agreement:

1. **Plan first.** Before writing code, produce an Implementation Plan artifact (modules, data flow, milestones, risks, open questions) and wait for my approval.
2. **Then build in milestones** (section 14). After each milestone, run the quality gates (section 13) and report results.
3. **Never silently guess.** If the data contradicts this brief, or a library has no Python 3.14 wheel, stop and tell me. Do not downgrade Python or drop a requirement quietly.
4. **Never log, print, commit or transmit row-level data.** Use only synthetic fixtures in tests (section 12).
5. **Rules are configuration, not code.** Changing thresholds, RG lists, enabled rules or applicable work-item types must need only a YAML edit, with no code change.

---

## 1. Business goal

Every work item (WI) in the RQO export carries a BM Number (column `Account Number`). Effort booked on a WI is only billable if its BM Number is correctly set up in the MCR plan. Today this is checked by hand.

The tool must, in one click:

1. Accept two Excel files (RQO export and MCR plan).
2. Run a configurable set of rules.
3. Return **OK / NOT OK per work item**, with a precise, human-readable comment for every rule that failed.
4. Provide an on-screen result table and a downloadable Excel report.

The ruleset will change from project to project, so the design must be extensible (section 5).

---

## 2. Technology constraints

| Area | Requirement |
|---|---|
| Language | **Python 3.14.7**. Set `requires-python = ">=3.14,<3.15"`. Do not use free-threaded builds |
| Backend | FastAPI + Uvicorn, server-side rendering with Jinja2 |
| Frontend | **HTML and CSS only** (Jinja2 templates plus static CSS). The core flow must work with JavaScript disabled. A tiny optional vanilla-JS file (table filter/sort, under 150 lines, no framework, no CDN) is allowed as progressive enhancement |
| Data | pandas, with the `python-calamine` engine for fast `.xlsx`/`.xls` reading (the MCR file has about 114k rows x 38 columns). Fall back to `openpyxl` if calamine is unavailable |
| Config and validation | Pydantic v2 + PyYAML (`yaml.safe_load` only) |
| Report export | `xlsxwriter` or `openpyxl` |
| Quality | pytest, pytest-cov, hypothesis, ruff, mypy (strict), bandit, pip-audit |
| Packaging | `pyproject.toml`, a lock file with hashes (uv or pip-tools), Dockerfile (non-root, slim, pinned base image) |
| Database | **None.** Stateless processing. Nothing persisted except a metadata-only audit log (section 9) |
| External network | **None at runtime.** No CDN, web fonts, telemetry, or external API calls. No AI/LLM in the decision path |

Verify every dependency has a Python 3.14 wheel before adding it, and pin exact versions.

---

## 3. Input data specification (verified against the real sample files)

### 3.1 RQO export (`<timestamp>_RQONE########.xlsx`, previously called ".xls", the sample is `.xlsx`; accept `.xlsx` and `.xls`)

- Workbook with **11 sheets**. **9 are data sheets**, all with the same 29-column header on row 1: `Inbox, MS EEI, CaS, HWE, P-RES, System, Sync, no_action, Porsche`.
- **Ignore** sheets `Team_Availability` and `Load_Curve` (not work-item data).
- Sheet list must be configurable (`include_sheets` / `exclude_sheets`), so a new sheet is picked up or skipped without code changes. Default: read every sheet that contains the required columns and warn about sheets that do not.
- Sample size: **173 rows** in total. `ID` (format `RQONE\d{8}`) is unique across sheets, but still de-duplicate by `ID` and raise a data-quality warning if duplicates appear.
- `Type` values seen: `W` (126), `I-FD` (18), `I-FD/IRM` (16), `BC` (13).

Columns used (all others must be **dropped at load time**):

| Column | Use |
|---|---|
| `ID` | Work-item key |
| `Type` | Applicability of rules |
| `Title` | Display |
| `Account Number` | **BM Number** (rules 1-5) |
| `RQ1 Effort` | Effort in hours **[CONFIRM unit = hours]** (rule 4). 50 of 173 are blank |
| `LC-State`, `Assignee` | Display and follow-up (Assignee is personal data; see section 9) |
| sheet name | Stored as `source_sheet` |

**Account Number quirks found in the sample:**

- 42 blank cells: all 13 `BC`, 24 `W`, 4 `I-FD`, 1 `I-FD/IRM`.
- 9 cells contain **two BM Numbers separated by a space**, e.g. `BM-00101099_003 BM-00101099_006`. Parse with regex `BM-\d{8}_\d{3}`, do not split on whitespace blindly.
- Normalise: trim, collapse whitespace, uppercase, treat hidden characters such as NBSP, zero-width space, or a BOM as whitespace. Report any non-empty token that does not match the pattern as **malformed BM** (a data-quality finding, which also fails rule 1).

### 3.2 MCR plan (`MCR_PLAN_<ddmmyyyy>.xlsx`)

- One sheet (`Sheet1`), **114,082 rows x 38 columns**, **12,463 distinct `MCR ID`**.
- **`MCR ID` is the BM Number** (format `BM-########_###`, 100% conform in the sample).
- It is **one-to-many**: one MCR ID has many rows (one per Task x Resource Group). Mean 9, max 621 rows.
- `Unit of Measure` is `H` (hours) on every row. Reject or warn if any other unit appears.

Columns used (drop everything else at load time):

| Column | Use |
|---|---|
| `MCR ID` | Join key |
| `Resource Group ID` | Rule 2 (read as **string**, never as number) |
| `MCR ID Status` | Rule 3. Constant per MCR in the sample. Values: WORK, PLAN, HOLD, PEND, RESV, LOST, WISH, PREP, END |
| `Planned Efforts` | Rules 4, 5 (hours; 24,402 rows are 0) |
| `MCR Start Date`, `MCR End Date` | Rule 5. **Not constant per MCR**: start varies in 2,805 MCRs and end in 2,077, because they are stored per task row |
| `Record Date` | Snapshot date of the plan (24.09.2026 in the sample); used for the staleness warning |
| `Unit of Measure` | Validation only |

### 3.3 Loading rules

- Validate required columns by exact name after trimming and case-folding. On a mismatch, show a clear error listing the missing and the unexpected columns. Never crash with a stack trace.
- Read all IDs as strings (`dtype=str`), then convert numerics explicitly with error capture. Never let Excel float conversion corrupt `1040205` into `1040205.0`.
- For the MCR plan, **filter early**: after parsing the RQO file, keep only MCR rows whose `MCR ID` appears in the RQO BM set (data minimisation, lower memory).
- Limits (configurable): max upload 50 MB per file, max 500k rows per file. Reject encrypted files, macro-enabled files (`.xlsm`), and files whose magic bytes do not match their extension.

---

## 4. Rules specification

Each rule has: `id`, `name`, `enabled`, `severity` (`error` makes the item NOT OK, `warning` leaves it OK with a note), `params`, and optional `depends_on`.

Evaluation unit is the pair **(work item, BM Number)**. A WI with two BMs yields two pairs, and the WI is NOT OK if any error-severity rule fails on any pair. Comments must name the BM that failed.

Rule results: `PASS`, `FAIL`, `WARN`, `SKIPPED` (dependency failed, so the check is meaningless), `N/A` (rule does not apply). **Collect all failures, never stop at the first one.**

### R1: BM Number present

- Applies to WI types in `applies_to_types` (default `[W, I-FD, I-FD/IRM]`). **[CONFIRM]** All 13 `BC` items in the sample have no BM; I assumed `BC` (baseline/release containers) are exempt because the requirement says "Wis and Issues". Make this a one-line config change.
- FAIL if `Account Number` is blank, or contains no valid BM token, or contains malformed tokens.
- Comment: `R1: BM Number missing (Type W)` or `R1: malformed BM value 'BM-123'`.
- If R1 fails, R2 to R5 are `SKIPPED` for that WI.

### R2: BM mapped to the required Resource Groups

- Params: `required_rg_ids: ["1040205", "1040201", "1020550"]`, `match_mode: any | all` (**default `any`** **[CONFIRM]**).
- Look up the BM in the MCR plan and collect its set of `Resource Group ID`s.
- FAIL (a) if the BM is not found in the plan at all: `R2: BM-00003691_044 not found in MCR plan`; (b) if the intersection with `required_rg_ids` is empty (`any`) or incomplete (`all`): `R2: BM-... has none of RG 1040205/1040201/1020550 (mapped RGs: 1021253, 7074)`. Truncate long RG lists to 10 entries plus `+N more`.
- Sample indication (any-mode): 20 pairs fail because the BM is not in the plan, 23 because it has none of the three RGs, 97 pass. With `all`, far fewer pass: the business must pick the mode.

### R3: MCR ID Status = WORK

- Params: `allowed_status: ["WORK"]` (a list, so `["WORK","PLAN"]` can be allowed later).
- Compare case-insensitively after trimming. If a BM has several distinct statuses across rows, FAIL with `R3: inconsistent statuses` and list them.
- Comment: `R3: MCR status is HOLD (expected WORK)`.
- `depends_on: R2` (if the BM is not in the plan there is no status).

### R4: Planned Effort > RQ1 Effort

- Params: `comparison: gt` (strict "more than"; the `ge` option must exist), `planned_scope: target_rgs | all_rgs` (**default `target_rgs`** **[CONFIRM]**), `aggregation: per_bm_sum | per_item` (**default `per_bm_sum`** **[CONFIRM]**), `missing_rq1: treat_as_na | treat_as_zero` (default `treat_as_na`).
- `planned_scope = target_rgs`: sum `Planned Efforts` only over MCR rows whose RG is in `required_rg_ids`. `all_rgs`: sum over all rows of the MCR.
- `aggregation = per_bm_sum`: **many WIs share one BM** (in the sample `BM-00090902_018` has 14 WIs and `BM-00100586_003` has 9), so the BM's planned budget must cover the **sum of RQ1 Effort of all WIs on that BM**. Every WI on the BM gets the same verdict, with a comment showing both numbers. `per_item` compares each WI's RQ1 Effort individually. Always show the per-item figure in the Excel details too.
- WIs with several BMs: compare the WI's RQ1 against the **combined** planned effort of its BMs, exclude it from the per-BM demand sums, and add a WARN `R4: effort cannot be split across multiple BMs`.
- Blank `RQ1 Effort` with `treat_as_na`: rule is `N/A` with a WARN `R4: RQ1 Effort empty, cannot compare`.
- Comment: `R4: Planned 0.5 h <= RQ1 demand 1,270 h on BM-00100586_003 (9 WIs, scope: RG 1040205/1040201/1020550)`.
- Sensitivity warning, because the scope setting changes results heavily: on the sample, comparing per item against the three target RGs fails 47 of 120 matched pairs, against all RGs only 1. Mention both numbers in the report so the business can choose.
- Use `Decimal` or round to 3 decimals before comparing; never compare raw floats.
- `depends_on: R2`.

### R5: MCR period is realistic for the effort (two sub-checks)

Scope rows: the same `planned_scope` as R4. Window = `min(MCR Start Date)` to `max(MCR End Date)` over scope rows with `Planned Efforts > 0` (if none, over all scope rows). Warn if the dates vary inside the BM (`R5: start dates differ across tasks, using earliest/latest`).

**R5a, future runway** (user: "at least 2-3 months vs. current date"):
- Params: `reference_date` (default: today, overridable in the UI for reproducibility), `fail_below_months: 2`, `warn_below_months: 3`.
- FAIL if `MCR End Date < reference_date + 2 months`. WARN if it is under 3 months.
- Also WARN if `MCR End Date > reference_date + 10 years` (sentinel, the sample contains a date in 2149).

**R5b, effort fits the window** (user: "8.5 hrs per day, realistic time, versatile with the amount of effort"):
- Params: `hours_per_day: 8.5`, `working_days: Mon-Fri`, optional `holidays_file` (CSV of dates), `fte_bands`.
- `required_days = ceil(planned_hours / 8.5)`. `available_days` = working days in the window, inclusive. `implied_fte = required_days / available_days`.
- FAIL if `implied_fte` exceeds the maximum allowed for the effort band. Default bands (**placeholders to calibrate later, as the user said "we can improvise later"**):

| Planned hours (scope) | Max implied FTE |
|---|---|
| 0 - 100 | 1 |
| 100 - 1,000 | 3 |
| 1,000 - 10,000 | 10 |
| above 10,000 | 40 |

- Planned effort of 0 means R5b is `N/A`. The comment must always state the numbers: `R5b: 5,418 h needs 638 working days at 8.5 h/day; window 01.10.2025-31.03.2027 has 390 days, implied 1.6 FTE (limit 10, illustrative figures)`.
- Keep the check as a **pluggable strategy** (`CapacityModel` interface) so a better model can replace the band table later.
- `depends_on: R2`.

### Result roll-up

- WI result = `NOT OK` if any `error`-severity rule is `FAIL` on any pair, else `OK` (warnings are listed but do not change the verdict).
- Also provide BM-level roll-up (BM is OK only if all its WIs are OK).
- `comments` = deterministic, semicolon-separated, ordered by rule id, no free-form text.

---

## 5. Architecture (build exactly this separation)

```
billability_checker/
├── pyproject.toml / lock file / Dockerfile / README.md / SECURITY.md
├── config/
│   ├── default_ruleset.yaml        # schema mapping + rules (section 6)
│   └── holidays.example.csv
├── src/billability/
│   ├── api/            # FastAPI app, routes, upload handling, CSRF, security headers
│   ├── ingestion/      # readers (calamine/openpyxl), column mapping, normalisers
│   ├── validation/     # data-quality checks, separate from billability rules
│   ├── domain/         # typed models: WorkItem, BMRecord, RuleResult, RunResult
│   ├── rules/          # base.py (Rule ABC), registry.py, r1_...r5_..., capacity_models.py
│   ├── engine/         # pipeline orchestration, dependency resolution, roll-up
│   ├── reporting/      # xlsx writer (sanitised), summary builder
│   ├── config/         # Pydantic settings + ruleset schema + loader
│   ├── security/       # file checks, sanitiser, temp-file manager
│   └── cli.py          # `python -m billability run --rqo A --mcr B --out report.xlsx`
├── web/
│   ├── templates/      # base.html, index.html, results.html, error.html
│   └── static/css/     # app.css (no external assets, no inline styles)
└── tests/              # unit, property, integration, security, golden
```

**Extensibility contract:**

```python
class Rule(ABC):
    id: str
    def __init__(self, cfg: RuleConfig): ...
    def evaluate(self, ctx: EvaluationContext) -> list[RuleOutcome]: ...  # pure, no I/O
```

- Rules are registered in a registry by `type` string. The YAML picks a rule by `type` and passes `params`. A new project that needs new logic adds one Rule class and one YAML entry.
- Rules are pure functions of the context. Each rule runs in an isolated try/except: a bug in one rule yields `ERROR: rule R4 failed internally` for the affected items and a clear banner, and **must not crash the run or flip a verdict to OK**.
- Use vectorised pandas (groupby/merge and boolean masks). No `iterrows` over the 114k-row MCR table.
- The domain and rules layers must not import FastAPI or pandas I/O (testable in isolation).

---

## 6. Ruleset configuration (YAML, validated by Pydantic; invalid config fails fast with a readable error)

```yaml
ruleset:
  id: epm_default
  version: 1
  description: "RQO vs MCR plan billability"

schema_mapping:
  rqo:
    wi_id: "ID"
    wi_type: "Type"
    title: "Title"
    bm_number: "Account Number"
    rq1_effort: "RQ1 Effort"
    lc_state: "LC-State"
    assignee: "Assignee"
    include_sheets: []                       # empty = all with required columns
    exclude_sheets: [Team_Availability, Load_Curve]
  mcr:
    mcr_id: "MCR ID"
    resource_group_id: "Resource Group ID"
    status: "MCR ID Status"
    planned_effort: "Planned Efforts"
    start_date: "MCR Start Date"
    end_date: "MCR End Date"
    record_date: "Record Date"
    unit: "Unit of Measure"
    expected_unit: "H"

bm_pattern: 'BM-\d{8}_\d{3}'
reference_data:
  required_rg_ids: ["1040205", "1040201", "1020550"]

rules:
  - {id: R1, type: bm_present, severity: error, params: {applies_to_types: [W, I-FD, I-FD/IRM]}}
  - {id: R2, type: bm_has_resource_group, severity: error, depends_on: [R1],
     params: {rg_ref: required_rg_ids, match_mode: any}}
  - {id: R3, type: mcr_status_in, severity: error, depends_on: [R2], params: {allowed: [WORK]}}
  - {id: R4, type: planned_exceeds_rq1, severity: error, depends_on: [R2],
     params: {comparison: gt, planned_scope: target_rgs, aggregation: per_bm_sum, missing_rq1: treat_as_na}}
  - {id: R5a, type: mcr_end_runway, severity: error, depends_on: [R2],
     params: {fail_below_months: 2, warn_below_months: 3, sentinel_years: 10}}
  - {id: R5b, type: effort_fits_window, severity: error, depends_on: [R2],
     params: {hours_per_day: 8.5, working_days: [Mon,Tue,Wed,Thu,Fri], planned_scope: target_rgs,
              fte_bands: [{up_to: 100, max_fte: 1}, {up_to: 1000, max_fte: 3},
                          {up_to: 10000, max_fte: 10}, {up_to: null, max_fte: 40}]}}

output:
  include_assignee: true
  max_comment_length: 500
```

Config rules: unknown keys are rejected, `depends_on` cycles are rejected, rule ids are unique, and the ruleset `id`+`version` is stamped into every report.

---

## 7. Processing pipeline

1. **Upload and pre-checks** (size, extension, magic bytes, no macros).
2. **Load** only the needed columns into typed frames. Record SHA-256 of each file.
3. **Normalise** (trim, case, hidden characters, BM tokenisation, numeric and date parsing with error capture).
4. **Data-quality report** (kept separate from billability verdicts): missing required columns, duplicate WI IDs, malformed BMs, non-numeric efforts, unit not `H`, unparseable or inverted dates (`end < start`), empty sheets, MCR snapshot older than `stale_after_days` (default 30; the sample snapshot is about 80 days older than the RQO export, so this warning will fire).
5. **Explode** WIs to (WI, BM) pairs. Build per-BM aggregates from the MCR plan once: RG set, statuses, planned effort by scope, window dates by scope.
6. **Evaluate rules** in dependency order, collecting every outcome.
7. **Roll up** per WI and per BM.
8. **Render** the result page and the Excel report. Persist nothing but the metadata audit record.

---

## 8. Output specification

### 8.1 Results page

- Summary cards: total WIs, OK, NOT OK, WIs with warnings, data-quality issues, ruleset version, reference date, file names and hashes (first 12 chars).
- A table with columns: `WI ID`, `Type`, `Title`, `Assignee` (if enabled), `BM Number(s)`, **`Result`** (OK in green, NOT OK in red, never conveyed by colour alone, so also show text and an icon), `Failed rules`, `Comments`, and compact R1-R5 status chips.
- Filters via pure HTML: result tabs (All, OK, NOT OK), a rule filter, and a type filter implemented with query parameters and server-side rendering. Optional JS may add instant filtering.
- Top failing rules (count per rule), and a BM-level view.

### 8.2 Excel report (`billability_report_<runid>.xlsx`)

| Sheet | Content |
|---|---|
| `Summary` | Counts, top failing rules, run metadata (ruleset id and version, engine version, reference date, file names and SHA-256, run time, user if known) |
| `Work Items` | One row per WI: all columns from 8.1, one column per rule (PASS/FAIL/WARN/SKIPPED/N/A), plus supporting figures: mapped RGs, MCR status, planned effort (scope), BM-level RQ1 demand, per-item RQ1, window start/end, required vs available days, implied FTE |
| `BM Rollup` | One row per BM: WI count, verdict, failing rules |
| `Data Quality` | Every data-quality finding with sheet and row reference |
| `Rules Applied` | The effective ruleset (rule ids, params) so the report is self-explaining |

Formatting: frozen header, autofilter, conditional colours, sensible column widths, wrapped comments. **Sanitise every string cell against formula injection** (prefix a single quote when it starts with `=`, `+`, `-`, `@`, tab, or CR) and strip control characters.

### 8.3 CLI

`python -m billability run --rqo <file> --mcr <file> --ruleset config/default_ruleset.yaml --reference-date 2026-12-13 --out report.xlsx` with a non-zero exit code on data errors, and `--fail-on-not-ok` for CI use.

---

## 9. Privacy and security requirements (non-negotiable)

- **Data minimisation:** read only the columns listed in 3.1/3.2. Everything else is discarded at load.
- **No persistence of business data:** uploads go to a per-request temp directory (permissions `0700`), are deleted in a `finally` block, and nothing is written to disk besides the generated report, which is deleted after download or a TTL (default 15 minutes). Run results live in memory only, keyed by an unguessable run id (128-bit random), bound to the session.
- **Audit log (append-only, JSON lines):** timestamp, run id, ruleset id/version, engine version, file names, SHA-256, row counts, OK/NOT OK counts. **Never** row data, BM numbers, names, or titles.
- **Logging hygiene:** a logging filter must drop anything that looks like row data. Exceptions are logged with type and location, not with cell contents. Add a test that proves this.
- **Network:** bind to `127.0.0.1` by default. The docs must explain how to deploy behind an authenticating reverse proxy (OIDC/SSO) for multi-user use. Provide a pluggable auth dependency, with a no-op implementation for local single-user mode.
- **Web hardening:** CSRF token on the upload form; strict security headers (`Content-Security-Policy: default-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'; form-action 'self'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` on results and reports); Jinja2 autoescape on; **no inline styles or scripts**; basic rate limiting on upload; random server-side file names (never trust the client file name).
- **File safety:** zip-bomb protection (max uncompressed size and compression ratio for `.xlsx`), reject `.xlsm`, external links and OLE objects, do not evaluate formulas (read cached values only), and stream parsing where possible.
- **Personal data:** `Assignee` contains personal names. It is displayed only when `output.include_assignee` is true, never logged, and never written to the audit log.
- **Supply chain:** pinned and hashed dependencies, `pip-audit` and `bandit` in the quality gates, non-root container, read-only filesystem except the temp directory.
- Document a short threat model and a privacy note in `SECURITY.md`.

---

## 10. Frontend specification (HTML + CSS)

- Single page flow: **Upload RQO file, upload MCR file, (optional) ruleset dropdown and reference date, one primary button "Run Billability Check"**. Show a processing state (a server-rendered intermediate page or a CSS-only spinner).
- Clean, professional, neutral design: system font stack, no external fonts or icons (inline SVG or Unicode only), a CSS variable palette, **light and dark mode** via `prefers-color-scheme`, responsive layout, sticky table header, horizontally scrollable wide table.
- Accessibility (WCAG 2.1 AA): semantic HTML, labels bound to inputs, visible focus states, contrast of at least 4.5:1, `aria-live` for status messages, result conveyed by text as well as colour, keyboard-operable.
- Friendly error page for validation errors (missing columns, wrong file type, too large) that tells the user exactly what to fix.
- Print stylesheet for the results page.

---

## 11. Non-functional requirements

- **Performance:** full sample run (114k MCR rows + 173 WIs) in under **10 seconds** on a laptop; memory under 1 GB; handle 500k-row MCR files without failing. Add a benchmark test.
- **Determinism:** the same inputs + ruleset + reference date must produce byte-identical comments and verdicts (sort everything, no set-ordering leaks).
- **Reproducibility:** stamp ruleset version, engine version, reference date and file hashes in every report.
- **Error handling:** typed exceptions (`DataValidationError`, `ConfigError`, `RuleExecutionError`), user-safe messages, correlation ids in logs.
- **Time handling:** all dates as `datetime.date`. Reference date is explicit and displayed. No dependence on the server timezone beyond "today" default.
- **Typing and style:** full type hints, mypy strict clean, ruff clean, docstrings on public APIs.

---

## 12. Testing and acceptance criteria

**Test data:** build **synthetic fixtures** (a generator script, fixed seed) that mimic the real structure, including every quirk listed in section 3. Do not copy real rows into the repository. The real sample files may be used only locally for the smoke test below and must be git-ignored.

**Unit and property tests:** each operator and rule, boundary cases (equal effort for `gt` and `ge`, exactly 2 and 3 months of runway, zero effort, one-day window, window across a weekend, holiday file), BM normalisation (NBSP, lowercase, trailing spaces, two BMs in one cell, malformed), RG read as string (`1040205` vs `1040205.0`), duplicate and conflicting MCR rows, hypothesis tests that rule evaluation never raises on arbitrary strings and numbers.

**Security tests:** formula injection in exported cells, oversized and zip-bomb files, wrong magic bytes, `.xlsm`, path traversal in file names, CSRF missing, log output contains no row data.

**Smoke test on the real sample files (local only). Expected values:**

| Check | Expected |
|---|---|
| RQO data sheets read / ignored | 9 / 2 |
| RQO rows | 173 (126 W, 18 I-FD, 16 I-FD/IRM, 13 BC) |
| Rows with blank `Account Number` | 42 (BC 13, W 24, I-FD 4, I-FD/IRM 1) |
| Cells with two BM numbers | 9 |
| Distinct BM numbers in RQO | 84, of which **67 found** in MCR plan and **17 not found** |
| (WI, BM) pairs | 140 (120 matched, 20 not in plan) |
| R2, `any` mode | 20 fail (not in plan), 23 fail (no target RG), 97 pass |
| R3 on matched pairs | 116 WORK, 4 other (2 HOLD, 1 WISH, 1 RESV) |
| MCR rows / distinct MCR IDs | 114,082 / 12,463 |
| R1 with default config | the 29 non-BC items without BM fail (24 W, 4 I-FD, 1 I-FD/IRM); the 13 BC are `N/A` |

If your numbers differ, **stop and investigate before continuing**. Report the discrepancy to me.

**Acceptance (definition of done):**

1. Upload two files, click once, see OK / NOT OK with correct per-rule comments.
2. Changing `required_rg_ids`, `match_mode`, `allowed` statuses, `applies_to_types`, thresholds, or disabling a rule in YAML changes behaviour with **no code change**.
3. All quality gates green: `ruff`, `mypy --strict`, `pytest --cov` (at least 90% on `rules/` and `engine/`), `bandit`, `pip-audit`.
4. Docker image builds, runs as non-root, passes a health check.
5. No network calls at runtime (verify with a test that blocks sockets).
6. README with 5-minute quick start, ruleset authoring guide (how to add a rule), and troubleshooting.

---

## 13. Quality gates (run after every milestone)

```
ruff check . && ruff format --check .
mypy --strict src
pytest -q --cov=src --cov-fail-under=85
bandit -r src -ll
pip-audit
```

---

## 14. Milestones

1. **M0, Plan artifact:** architecture, module list, risks, answers to the [CONFIRM] items you would like to challenge. Wait for approval.
2. **M1, Foundation:** project skeleton, config schema + loader, domain models, logging with the privacy filter, CI scripts.
3. **M2, Ingestion and data quality:** readers, normalisers, BM tokeniser, data-quality report, synthetic fixture generator, smoke test on the real sample.
4. **M3, Rule engine:** Rule ABC, registry, dependency resolver, R1-R5b, roll-up, full unit tests.
5. **M4, Reporting and CLI:** Excel writer with sanitisation, summary, CLI.
6. **M5, Web UI:** FastAPI app, HTML/CSS templates, security headers, CSRF, error pages, accessibility pass.
7. **M6, Hardening:** security tests, benchmark, Docker, SECURITY.md, README, final review.

---

## 15. Open questions to raise in your plan (do not silently decide)

1. **R1:** Are `BC` items exempt from needing a BM Number? (Default: yes.)
2. **R2:** Must the BM map to **any** of the three RGs or **all** three? (Default: any.)
3. **R4:** Compare planned effort of **only the three RGs** or **all RGs** of the MCR, and compare each WI individually or the **sum per BM**? (Defaults: three RGs, sum per BM.) The sample shows this choice moves failures from 1 to 47 of 120.
4. **R4:** Is `RQ1 Effort` in hours, same as `Planned Efforts`?
5. **R5:** Calibrate the FTE bands and the 2-month fail / 3-month warn runway, and decide whether a holiday calendar is needed.
6. **Reference date and freshness:** the MCR snapshot is dated 24.09.2026 and the RQO export 01.12.2026. Which snapshot age is acceptable?
7. **Multi-user deployment:** is SSO required now, or is this a local single-user tool in phase 1?
