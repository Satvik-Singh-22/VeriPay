# M4 Implementation Plan: Dashboard, Hardening, and Metrics

## Goal Description

Complete **Milestone 4 (M4)** of VeriPay (`T4.1`–`T4.5` and M4 Exit Gate) on top of the completed M0–M3 codebase (265 passing tests). M4 hardens the system for demo and production readiness by:
1. **T4.1 — Dashboard, Result Page & Audit Viewer:** Adding `GET /invoices` (filtered list), enhancing the review/result UI with `frontend-design` intentional typography/palette/layout, full validation breakdown (`passed`, `failed`, `skipped`), explicit `"not implemented"` three-way matching status, chronological audit trail viewer, and direct original-PDF link.
2. **T4.2 — Error Handling & Recovery:** Recording accurate stage-specific error codes and scrubbed error summaries, adding `POST /invoices/{id}/reprocess` (plus UI retry action), and verifying fault-injection recovery at every pipeline stage without losing input files or partial DB state.
3. **T4.3 — Security Basics:** Replacing raw-token cookies with HMAC-SHA256 signed, expiring session cookies; extending auth to ingestion, audit, list, and reprocess endpoints; adding security headers; adding a `LogScrubbingFilter` + structured ID-only logging (`Hard Rule 11`); supporting optional encryption at rest; and documenting data retention (`RETENTION_DAYS`).
4. **T4.4 — Fixture Completion & Metrics:** Completing all 16 Spec s11 fixtures with canonical field expectations plus an extended synthetic corpus (32 total labelled invoices across text, clean scan, degraded scan, and edge cases), and building `scripts/run_fixtures.py` to compute all 8 metrics and output `docs/METRICS.md` with **0.00% false approval rate**.
5. **T4.5 — Demo Script:** Writing `docs/DEMO.md` with reproducible clean-checkout commands and expected outcomes for the happy path and edge cases 1–4.

---

## User Review Required

> [!IMPORTANT]
> **Auth on Ingestion & Audit Endpoints (T4.3):** Currently `POST /invoices` and `GET /invoices/{id}/audit` are unauthenticated (`docs/ASSUMPTIONS.md` #22). Enabling authentication on them in T4.3 will require updating existing M1 tests (`tests/api/test_upload.py`) to send a `Bearer` token or session cookie, alongside new `401`/`403` tests.

> [!NOTE]
> **Encryption at Rest (`cryptography`):** `cryptography` is not currently installed in `.venv`. We propose supporting optional Fernet encryption at rest via `STORAGE_ENCRYPTION_KEY` when `cryptography` is available (and `0o600` file permissions otherwise), rather than rolling custom cryptography or requiring network/PyPI access in sandboxed environments.

---

## Potential Issues & Resolutions

| # | Potential Issue | Impact | Resolution |
|---|---|---|---|
| 1 | **Enabling auth on `POST /invoices` and `GET /invoices/{id}/audit` breaks M1 tests** | `tests/api/test_upload.py` calls upload and audit without credentials. | Update `test_upload.py` helper `_upload()` to pass `Authorization: Bearer reviewer-token` (or fixture header) and add explicit unauthenticated `401` tests. Keep `/health`, `/login`, `/logout` public. |
| 2 | **`pipeline/runner.py` hardcodes `"EXTRACTION_FAILED"` for all stage failures** | Failures in `evidence_gathered`, `decided`, or `normalised` report misleading error codes, and `run_all` skips `failed` jobs. | Map each stage to a clear error code (e.g. `OCR_FAILED`, `EXTRACTION_FAILED`, `NORMALISATION_FAILED`, `EVIDENCE_FAILED`, `DECISION_FAILED`), store a scrubbed `type(exc).__name__` summary in `last_error`, and add `POST /invoices/{id}/reprocess` to reset/re-enqueue from a chosen or failed stage. |
| 3 | **`tests/fixtures/test_expected.py` asserts `len(entries) == 16` in `fixtures/expected/`** | Spec s11 asks for 30–50 labelled invoices for metrics, which would break the 16-row assertion if added to `fixtures/expected/`. | Keep the 16 Spec s11 files in `fixtures/expected/*.json` (upgrading `"stub": false` with `expected_canonical` fields) and place the 16+ extended variation fixtures in `fixtures/corpus/*.json`. `scripts/run_fixtures.py` runs both directories (32+ invoices total). |
| 4 | **`LogScrubbingFilter` missing nested dict/JSON or third-party logs** | Invoice text, vendor names, or amounts could leak via SQLAlchemy `echo`, uvicorn access/error logs, or exception tracebacks. | Attach `LogScrubbingFilter` to the root logger (affecting all handlers/children), scrub known sensitive keys (`vendor`, `gstin`, `amount`, `grand_total`, `invoice_number`, `Authorization`, `veripay_session`) and regex patterns (GSTINs, currency amounts), and keep `engine = create_async_engine(..., echo=False)`. |
| 5 | **Session cookie stores raw bearer token** | Anyone reading cookie value obtains the long-lived API token; no expiry enforcement. | Sign cookies as `base64url(payload).hmac_sha256_sig` with `user_id`, `role`, `exp`, and `SECRET_KEY`. Verify with `hmac.compare_digest` and check `exp > now`. |
| 6 | **UI redesign breaking M3 `test_review_ui.py` assertions** | `test_review_ui.py` asserts specific labels (`Original document`, `Extracted fields`, `Line items`, `Financial analysis`, `PO candidates`, `Resolution`, `flag-missing`/`flag-low`, form `action` URLs). | Preserve all semantic headings, form actions, and `.flag-*` classes while upgrading the layout, filterable queue/dashboard, validation tabs/groups, audit timeline, and CSS architecture. |
| 7 | **`scripts/run_fixtures.py` polluting `veripay_dev.db` or `var/`** | Running metrics against the dev DB could corrupt demo state or fail due to duplicate hashes across runs. | Run `scripts/run_fixtures.py` against an isolated temporary SQLite DB and temporary storage directory by default (with `--db` optional), ensuring repeatable, deterministic metrics. |

---

## Proposed Changes

### Component 1: T4.1 — Dashboard, Result Page, and Audit Viewer (`frontend-design`)

#### Design Plan (per `.agents/skills/frontend-design/SKILL.md`)
- **Subject & Audience:** Accounts-payable exception & audit workbench for AP reviewers and financial approvers.
- **Color Palette (Editorial Ledger):**
  - `--paper: #E7EAE4` (warm archival sage-grey ground)
  - `--panel: #F7F8F4` (crisp ledger sheet surface)
  - `--ink: #1B1D1C` (primary ink)
  - `--muted: #5A605C` (secondary metadata)
  - `--oxide: #B23A2E` (rejected / failed / low confidence)
  - `--green: #2F6B57` (approved / passed / verified)
  - `--ochre: #8A6200` (needs review / warning)
  - `--indigo: #2B3A67` (interactive links / focus / score bars)
- **Typography:**
  - Display & Section Headings: `"Iowan Old Style", "Palatino Linotype", "Palatino", "Georgia", serif`
  - Body & UI Controls: `"Aptos", "Calibri", "Segoe UI", sans-serif` (15px, line-height 1.55, max line length `< 80ch` for explanations)
  - Tabular Figures & IDs: `ui-monospace, "Cascadia Mono", "Consolas", monospace` with `font-variant-numeric: tabular-nums`
- **Layout:**
  - **Queue / Dashboard (`/review`):** Top utility header + compact filter bar (`status`, `decision`, `vendor`, `date` from/to) + status summary counts + dense ledger table with direct links to Review/Result and PDF.
  - **Result & Review Split-Pane (`/review/{invoice_id}` and `/invoices/{invoice_id}/result`):**
    ```
    +----------------------------------+------------------------------------------+
    | ORIGINAL DOCUMENT (55% / sticky) | DECISION RIBBON (status, summary, PDF)   |
    |  - Header bar + "Open PDF" link  |  - Invoice details & 3-way match notice  |
    |  - Embedded PDF <iframe/object>  |  - Extracted fields (confidence flags)   |
    |                                  |  - Line items & Financial reconciliation |
    |                                  |  - Vendor & Duplicate analysis           |
    |                                  |  - PO matching (selected + alternatives) |
    |                                  |  - Validation summary (pass/fail/skip)   |
    |                                  |  - Decision explanation & Audit trail    |
    |                                  |  - Reviewer actions (Correct/PO/Resolve) |
    +----------------------------------+------------------------------------------+
    ```
- **Principles:** Zero rounded-card SaaS clutter (`border-radius: 0`, hairline `1px` rules), no all-caps eyebrow spam, active-voice CTAs (`"Apply correction"`, `"Retry failed stage"`), and `prefers-reduced-motion` respected.

#### Files to Modify
- **[MODIFY] `app/review/payload.py`**:
  - Include `audit_events` (chronological list from `AuditRepository.list_for_invoice`) in `build_review_payload()`.
  - Include `three_way_matching: {"status": "not_implemented", "note": "Three-way matching (GRN) is not implemented — requires goods-receipt data."}`.
  - Include `processing_error` (latest failed `PipelineJob` stage + `last_error` if any).
  - Include `file_url: f"/invoices/{invoice.invoice_id}/file"`.
- **[MODIFY] `app/api/review.py`**:
  - Add `GET /invoices` endpoint with query filters: `status`, `decision`, `vendor`, `date_from`, `date_to`, `limit`, `offset` (requires `CurrentUser`).
- **[MODIFY] `app/api/ui.py`**:
  - Enhance `GET /review` to accept filter query params (`status`, `decision`, `vendor`, `date_from`, `date_to`) and pass them to `queue.html`.
  - Add `GET /invoices/{invoice_id}/result` (or alias to `review_detail` in read-only/result mode) so both `/review/{id}` and `/invoices/{id}/result` render the complete result + audit viewer.
  - Add `POST /review/{invoice_id}/reprocess` UI form handler for retrying failed stages.
- **[MODIFY] `app/api/templates/base.html`, `queue.html`, `review.html`**:
  - Add filter bar & processing-error badge to `queue.html`.
  - Add explicit `"Open original PDF"` link (`target="_blank"`), `"Three-way matching: Not implemented"` row, full Validation Summary (`passed`, `failed`, `skipped` collapsible/grouped lists), chronological **Audit trail** table, and `"Retry from failed stage"` form (when a failed job exists) in `review.html`.

---

### Component 2: T4.2 — Error Handling and Recovery

#### Files to Modify
- **[MODIFY] `app/pipeline/runner.py`**:
  - Map stage names to specific error codes (`typed -> INTAKE_FAILED`, `text_extracted -> OCR_FAILED`, `fields_extracted -> EXTRACTION_FAILED`, `normalised -> NORMALISATION_FAILED`, `evidence_gathered -> EVIDENCE_FAILED`, `decided -> DECISION_FAILED`).
  - Record `f"{error_code}: {type(exc).__name__}"` in `PipelineJob.last_error` (never raw exception message that might contain invoice text).
  - Add `reprocess_from_stage(session, invoice_id, stage, actor)` to validate `stage in STAGES`, mark jobs at/after `stage` for re-run (or enqueue `stage`), write a `"reprocess_requested"` audit event, and reset `invoice.status` appropriately.
- **[MODIFY] `app/api/main.py` (or `review.py`)**:
  - Add `POST /invoices/{invoice_id}/reprocess` accepting `{"stage": "<stage_or_failed>"}` (requires `ReviewerUser`), calling `reprocess_from_stage`, and returning updated job/invoice status.

---

### Component 3: T4.3 — Security Basics, Log Scrubbing & Retention

#### Files to Create / Modify
- **[NEW] `app/logging.py`**:
  - `LogScrubbingFilter(logging.Filter)` that redacts sensitive fields/patterns (GSTIN regex, bearer tokens, cookie values, currency/amount key-value pairs, vendor/invoice_number keys) from log records.
  - `configure_logging()` helper used at app startup and in tests, plus `log_pipeline_event(logger, *, invoice_id, stage, actor, result, reason_code=None)` that logs IDs/stages/codes only.
- **[MODIFY] `app/db/session.py`**:
  - Add `secret_key: str = "dev-insecure-secret-change-me"` (overridable via `SECRET_KEY`), `session_ttl_seconds: int = 28800`, `storage_encryption_key: str | None = None`, `retention_days: int = 2555` to `Settings`.
- **[MODIFY] `app/auth/__init__.py`**:
  - Add `sign_session_cookie(principal)` and `verify_session_cookie(cookie_value)` using HMAC-SHA256 + `exp` timestamp + `hmac.compare_digest`.
  - Keep `Authorization: Bearer <token>` support with `hmac.compare_digest` lookup.
- **[MODIFY] `app/api/main.py`**:
  - Protect `POST /invoices`, `GET /invoices/{invoice_id}/audit`, and `POST /invoices/{invoice_id}/reprocess` with `CurrentUser` / `ReviewerUser`.
  - Add HTTP security headers middleware (`X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: no-referrer`).
- **[MODIFY] `app/storage.py`**:
  - Support optional Fernet encryption at rest when `settings.storage_encryption_key` is set and `cryptography` is installed (raise clear `RuntimeError` if key is set without `cryptography`); always enforce `0o600` file mode.
- **[MODIFY] `README.md` & `.env.example`**:
  - Document `SECRET_KEY`, `STORAGE_ENCRYPTION_KEY`, `RETENTION_DAYS`, and the 7-year data retention policy for PDFs, `audit_events`, `decision_runs`, `review_actions`, and `var/rejected/`.

---

### Component 4: T4.4 — Fixture Completion, Metrics Runner & Report

#### Files to Create / Modify
- **[MODIFY] `tests/support/fixtures.py`**:
  - Add generators for all remaining Spec s11 scenarios (6–16): `missing_invoice_number`, `ambiguous_po`, `amount_above_po`, `blocked_vendor`, `cancelled_po`, `bundled_line_items`, `changed_bank_details`, `credit_note`, `invalid_gstin`, `corrupt_or_encrypted_pdf`, `concurrent_invoices`.
  - Add parameterised variations (scanned/degraded variants, multi-page, GSTIN checksum/state-code errors, tolerance boundary pass/fail, duplicate exact vs likely vs number-reuse) to reach **32+ labelled invoices** total.
- **[MODIFY] `fixtures/expected/*.json`**:
  - Populate `expected_canonical` (critical fields) and set `"stub": false` across all 16 Spec s11 JSON files.
- **[NEW] `fixtures/corpus/*.json`**:
  - Add 16+ additional labelled fixture descriptors so total labelled corpus is 32+ invoices (Spec s11 target: 30–50).
- **[NEW] `scripts/run_fixtures.py`**:
  - CLI (`python -m scripts.run_fixtures [--write-report docs/METRICS.md]`) that:
    1. Creates an isolated temporary SQLite DB and storage directory.
    2. Loads `fixtures/reference/` CSVs.
    3. Runs every fixture in `fixtures/expected/` and `fixtures/corpus/` (including concurrency and corrupt/encrypted intake).
    4. Prints a per-fixture comparison table (actual vs expected decision, reason codes, canonical fields, failure cause if any).
    5. Computes and prints all 8 metrics: false approval rate, critical-field extraction accuracy, PO match accuracy, duplicate precision & recall, financial calculation accuracy, auto-approval rate, review rate, average processing time.
    6. Exits non-zero if false approval rate > 0 or any fixture fails.
- **[NEW] `docs/METRICS.md`**:
  - Generated and committed baseline metrics report from `scripts/run_fixtures.py --write-report docs/METRICS.md`.

---

### Component 5: T4.5 — Demo Script

#### Files to Create / Modify
- **[NEW] `docs/DEMO.md`**:
  - Step-by-step clean-checkout walkthrough: environment setup, `alembic upgrade head`, `load_fixtures`, starting `uvicorn` + `run_worker.py`, logging in as `reviewer` / `approver`, running the Happy Path + Edge Cases 1–4, inspecting the Result & Audit Viewer UI, resolving Edge Case 1 & 3, and running `scripts/run_fixtures.py`.
- **[MODIFY] `docs/MILESTONES.md`**:
  - Tick T4.1–T4.5 and M4 Exit Gate as each task is completed and verified.

---

## Test Cases for Quality Checking & Verification Plan

### New & Updated Automated Tests
1. **`tests/api/test_result_and_list.py` (T4.1):**
   - `GET /invoices` with `status`, `decision`, `vendor`, `date_from`/`date_to` filters returns expected subsets; unauthenticated returns `401`.
   - `GET /review/{id}` and `GET /invoices/{id}/result` render all required sections for `APPROVED`, `NEEDS_REVIEW`, and `REJECTED` fixtures: invoice details, line items, PO matching, vendor validation, financial analysis, duplicate analysis, validation summary (`passed`, `failed`, `skipped`), decision, explanation, chronological audit trail, original PDF link, and `"not implemented"` three-way matching notice.
2. **`tests/pipeline/test_recovery.py` (T4.2):**
   - Fault-injection test across **every** pipeline stage (`typed`, `text_extracted`, `fields_extracted`, `normalised`, `evidence_gathered`, `decided`): verifies savepoint rollback, original PDF preserved unmodified, `pipeline_jobs.last_error` populated with stage-specific code (no invoice content), audit event written with `result="failed"`, and `POST /invoices/{id}/reprocess` resumes from the failed stage to completion without duplicate rows.
3. **`tests/security/test_security_basics.py` (T4.3):**
   - Unauthenticated requests to `POST /invoices`, `GET /invoices`, `GET /invoices/{id}/audit`, `POST /invoices/{id}/reprocess` return `401`.
   - Signed session cookie tests: valid signature succeeds, tampered signature/role rejected, expired cookie rejected.
   - Security headers (`X-Content-Type-Options`, `X-Frame-Options`) present on responses.
   - **Log scrubbing test:** runs a full fixture batch with `caplog` at `DEBUG` level and asserts zero occurrences of vendor names, GSTINs, invoice numbers, line descriptions, or monetary amounts in emitted logs.
   - **Encryption at rest test:** when `STORAGE_ENCRYPTION_KEY` is configured (tested with a mock/optional cipher or Fernet if present), stored bytes on disk do not contain `%PDF-` plaintext, while `read_bytes` returns the exact original PDF.
4. **`tests/fixtures/test_all_fixtures.py` (T4.4):**
   - Runs all 16 Spec s11 scenarios end-to-end and asserts expected decisions, reason codes, and zero false approvals.
   - Tests `scripts/run_fixtures.py` metric calculation functions (false approval rate, precision/recall, field accuracy) and report generation.
5. **Updated `tests/api/test_upload.py` (T4.3):**
   - Updated to authenticate uploads and audit reads; retains all corrupt/encrypted/oversized/non-PDF rejection assertions.

### Verification Commands
```bash
source .venv/bin/activate
pytest
ruff check .
mypy app
lint-imports
python -m scripts.run_fixtures --write-report docs/METRICS.md
```

### Manual Verification
- Follow `docs/DEMO.md` from a fresh DB (`alembic upgrade head`, `python -m scripts.load_fixtures`, `uvicorn app.api.main:app`, `python -m scripts.run_worker`), open `/review` in a browser, test queue filters, open an invoice result page, verify the PDF side-by-side, audit trail, validation groups, and three-way matching notice, and resolve Edge Case 1.
