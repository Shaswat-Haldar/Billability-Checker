# Security & Privacy Policy

## Threat Model & Mitigations

| Threat | Mitigation |
|---|---|
| **Excel Formula Injection** | Every string cell in exported `.xlsx` reports is sanitised via `sanitize_excel_cell()` (prefixes `'` on `=`, `+`, `-`, `@`, `\t`, `\r` and strips control characters). `xlsxwriter` disables `strings_to_formulas` and `strings_to_urls`. |
| **Malicious / Oversized Uploads** | Files are checked for size (<= 50 MB), extension (`.xlsx`/`.xls` only), magic bytes (`PK\x03\x04` / OLE2), zip-bomb compression ratio and uncompressed size, VBA macros (`xl/vbaProject.bin`), external links, and embedded OLE objects. |
| **Row-Level Data Persistence** | Stateless processing. Uploads go to per-request `0700` temp directories and are deleted in `finally`. Run results stay in memory only, bound to the session cookie and evicted after TTL (15 min). Reports are deleted from memory upon download. |
| **Log & Audit Leakage** | `PrivacyLogFilter` redacts BM numbers (`BM-########_###`), WI IDs (`RQONE########`), and suppresses row-data markers. `logs/audit.jsonl` records metadata and counts only—never row data, BM numbers, titles, or assignees. |
| **Personal Data (`Assignee`)** | Displayed in UI/Excel only when `output.include_assignee: true`; never logged or written to the audit log. |
| **Web Hardening (CSRF / XSS / Clickjacking)** | CSRF token required on `POST /check` (double-submit cookie + hidden form field). Jinja2 autoescape enabled. Strict CSP (`default-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'; form-action 'self'`), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` on results/reports. |
| **Network Exposure & Auth** | Binds to `127.0.0.1` by default. For multi-user deployment, place behind an authenticating reverse proxy (OIDC/SSO) forwarding `X-Forwarded-User` over TLS. |
