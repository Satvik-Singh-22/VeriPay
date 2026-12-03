# MILESTONES.md: Invoice Processing System

Execution plan and progress tracker for coding agents. Save as `docs/MILESTONES.md` (or `docs/PROGRESS.md`) in the repo.

Companion file: `docs/INVOICE_SYSTEM_SPEC.md` is the source of truth. Section numbers below (for example "Spec s5") refer to it. If this file and the spec disagree, the spec wins; record the conflict in `docs/ASSUMPTIONS.md`.

---

## Agent operating rules

1. Read `GEMINI.md` (or `AGENTS.md`), this file and the relevant spec sections before each task.
2. Work on **one task at a time**, in order. Do not start a task whose dependencies are unfinished.
3. **Tests first.** Write failing tests that encode the acceptance criteria, then implement.
4. A task is done only when: its acceptance criteria are met, all tests pass (`pytest`), lint passes, and the Definition of Done below holds.
5. After each task: tick the box, fill in the status line (date, commit hash, notes), and commit with message `T<id>: <title>`.
6. Do not weaken, delete or skip a test to make it pass. If a test seems wrong, stop and write the concern under "Blockers".
7. Obey the Hard rules in Spec s1. The most commonly violated ones:
   - `decide()` is pure (no DB, network, clock or randomness).
   - `app/extraction` and `app/decision` never import each other.
   - Never invent missing values; null is not zero.
   - Prefer NEEDS_REVIEW over APPROVED when uncertain.
   - Never log invoice contents.
   - Never trigger payments.
8. Ambiguity: choose the conservative behaviour and record it in `docs/ASSUMPTIONS.md`.
9. Do not begin a milestone until the previous milestone's **Exit gate** passes. Run the gate commands and paste results under the milestone.

### Definition of Done (every task)

- [ ] Acceptance criteria met
- [ ] Unit tests added and passing; no regressions
- [ ] Type hints on public functions; lint clean
- [ ] Audit event written where the task touches a pipeline stage or human action
- [ ] No secrets, invoice contents or personal data in logs
- [ ] Policy values read from `policy.yaml`, not hardcoded
- [ ] This file updated

### Blockers (agents add entries here instead of guessing)

- **M0 owner review pending.** The canonical schema (`app/contracts/invoice.py`) and policy
  (`policy/policy.yaml`) are ready for owner sign-off; this is the only open M0 exit-gate item.

---

## Repo layout (create in M0)

```
app/
  api/            FastAPI routes
  pipeline/       stage runner, job queue, idempotent stages
  ocr/            OcrEngine interface, Tesseract implementation, preprocessing
  contracts/      neutral canonical invoice, statuses and reason codes
  extraction/     canonical schema mapping, field evidence, source verification
  normalisation/  dates, numbers, currency, units, names, invoice-number keys
  evidence/       vendor lookup, PO candidates, duplicates, balances
  decision/       pure decide(), rules, explanation templates
  db/             models, migrations, repositories
  policy/         loader, validator, versioning
  tax/            GST rules behind a tax-rule interface
tests/            mirrors app/
fixtures/         synthetic PDFs plus expected-results JSON
policy/policy.yaml
docs/             spec, milestones, assumptions
```

---

## Status board

| Milestone | Status | Started | Finished |
| --- | --- | --- | --- |
| M0 Foundations | Done | 2026-11-28 | 2026-11-29 |
| M1 Ingestion and extraction | Done | 2026-11-30 | 2026-11-30 |
| M2 Evidence and decision engine | Done | 2026-12-01 | 2026-12-01 |
| M3 Review workflow | Done | 2026-12-01 | 2026-12-01 |
| M4 Dashboard, hardening, metrics | Done | 2026-12-01 | 2026-12-01 |
| M5 Extensions (optional) | Not started | | |

---

## M0. Foundations (3 to 4 days)

Goal: a runnable skeleton with the schema, policy, database and sample data in place. No pipeline logic yet.

### T0.1 Repo scaffold and tooling
- Depends on: none. Spec: s6.3, repo layout above.
- Create the layout above, `pyproject.toml` (Python 3.11+, FastAPI, SQLAlchemy, Alembic, Pydantic, pytest, ruff, mypy, import-linter), `README.md` with setup and run commands, `docs/ASSUMPTIONS.md`.
- Add `GEMINI.md` and `AGENTS.md` containing the Hard rules (Spec s1) and run commands.
- Add an import-linter contract: `app.decision` must not import `app.extraction`, `app.ocr`, `app.db` or `app.api`; `app.extraction` must not import `app.decision` or `app.evidence`; `app.contracts` must not import any application layer.
- **Acceptance:** `pytest`, `ruff check` and `lint-imports` all run and pass on the empty skeleton; README steps work from a clean checkout.
- [x] Done. Status: 2026-11-28 — scaffold, tooling and three import-linter contracts in place; `pytest`, `ruff` and `lint-imports` pass. No git repo exists, so no commit hash is recorded.

### T0.2 Canonical invoice schema
- Depends on: T0.1. Spec: s7.
- Pydantic models for `CanonicalInvoice`, `Vendor`, `Tax`, `LineItem`, `FieldEvidence` with `schema_version`, in the neutral `app/contracts/invoice.py` module. Export JSON Schema to `app/contracts/invoice.schema.json`.
- Distinguish null (not stated) from 0 (stated zero) for tax, discount, shipping.
- **Acceptance:** tests cover valid example, missing mandatory fields, null vs 0 handling, invalid currency code, negative quantities; JSON Schema validates the spec's example.
- [x] Done. Status: 2026-11-28 — Pydantic canonical schema and exported JSON Schema; null-vs-zero, currency, Literal/extra-key, date/bbox, negative-quantity and schema-sync tests pass.

### T0.3 Database schema and migrations
- Depends on: T0.1. Spec: s8.
- SQLAlchemy models and Alembic migration for all tables in Spec s8.1 to s8.3. Support PostgreSQL and SQLite (WAL).
- **Acceptance:** migration applies and rolls back cleanly on both; tests verify constraints (foreign keys, unique `file_sha256` is not required but indexed, extractions immutable by convention via repository API with no update method).
- [x] Done. Status: 2026-11-28 — 15 SQLAlchemy models, initial Alembic migration (including the invoice status CHECK constraint) and repositories; SQLite round-trip covered by tests. PostgreSQL 16 upgrade/downgrade verified manually with `alembic upgrade head` / `downgrade base`.

### T0.4 Policy loader and versioning
- Depends on: T0.1. Spec: s4.
- Load and validate `policy/policy.yaml` (Pydantic), store each published version in `policy_versions`, expose the active policy.
- **Acceptance:** invalid YAML (missing keys, negative tolerances, thresholds out of order) is rejected with clear errors; a changed file creates a new version; tests cover defaults from Spec s4.
- [x] Done. Status: 2026-11-28 — policy schema, Decimal YAML parsing, unknown-key/rule rejection, schema-resolved field paths, loader/cache and DB-backed version publishing; invalid YAML, defaults and version-drift tests pass.

### T0.5 Synthetic reference data and importers
- Depends on: T0.3. Spec: s2.3, s11.
- Create CSV samples: vendors (approved, pending, blocked, with aliases and tax IDs), purchase orders (open, closed, cancelled, tax-inclusive and exclusive), PO lines (including a PO of 1,00,000 INR for the split scenario and a PO with subtotal 10,000 plus 18% tax). Write importers for CSV and Excel.
- **Acceptance:** importers load the samples idempotently; bad rows are reported, not silently dropped; tests cover duplicates and missing columns.
- [x] Done. Status: 2026-11-28 — four sample CSVs, CSV/Excel importers and `scripts/load_fixtures.py`; idempotency, duplicate-row, missing-column and foreign-key tests pass.

### T0.6 Fixture plan
- Depends on: T0.5. Spec: s11.
- Create `fixtures/PLAN.md` and `fixtures/expected/*.json` stubs listing every fixture in Spec s11 with expected decision and reason codes. No PDFs yet.
- **Acceptance:** every row of the Spec s11 table has a fixture entry; a test checks the expected-results files parse and reference valid reason codes from Spec s5.
- [x] Done. Status: 2026-11-28 — `fixtures/PLAN.md` plus 16 expected-result stubs; coverage and reason-code validation tests pass.

### M0 Exit gate
- [x] `pytest`, `ruff check`, `mypy`, `lint-imports` all pass (119 tests and 3 contracts at 2026-11-29)
- [x] Migrations apply on SQLite and PostgreSQL (SQLite test; PostgreSQL 16 upgrade/downgrade verified)
- [x] Sample data loads (26 rows; second load is `unchanged=26`)
- [x] Owner reviews schema and policy. Gate result: PASSED — owner approved 2026-11-29. Review packet: `docs/M0_REVIEW.md`.

---

## M1. Ingestion and extraction (about 1 week)

Goal: upload a PDF and get a normalised canonical invoice with per-field evidence, regardless of text or scanned input.

### T1.1 Upload endpoint and file validation
- Depends on: M0. Spec: s10, s11.
- `POST /invoices`: accept PDF only, enforce size limit, detect encrypted and corrupt files, store original unmodified, compute SHA-256, create invoice record, enqueue job, return `invoice_id`.
- **Acceptance:** non-PDF, oversized, corrupt and password-protected files return clear errors and a REJECTED intake result with `INPUT_UNREADABLE_FILE`; the original file is preserved; audit event `received` written.
- [x] Done. Status: 2026-11-30 — `POST /invoices` added (FastAPI + `app/pipeline/intake.py`), atomic original/rejected storage in `app/storage.py`, rejections preserve bytes and write an audit event without an invoice row; `tests/api/test_upload.py` covers valid, non-PDF, oversized, corrupt, encrypted and audit retrieval. Upload size cap from policy (`intake.max_file_mb: 10`).

### T1.2 Pipeline runner
- Depends on: T0.3. Spec: s6.2.
- Stage runner over a DB-backed job table. Each stage reads from DB, writes outputs and an audit event in one transaction, and is idempotent and resumable from the failed stage.
- **Acceptance:** killing a run mid-stage and restarting resumes correctly; re-running a completed stage creates no duplicate rows; tests simulate failures.
- [x] Done. Status: 2026-11-30 — `app/pipeline/stages.py` (typed/text_extracted/fields_extracted/normalised), `app/pipeline/runner.py` (job claim/savepoint/audit-failure), `app/pipeline/intake.py` enqueue of `typed`; `scripts/run_worker.py` drains the queue; re-run of a finished invoice is a no-op and a simulated failure resumes cleanly (`tests/pipeline/test_runner.py`).

### T1.3 PDF type detection and native text
- Depends on: T1.1. Spec: s6.1, s6.4.
- Use PyMuPDF to classify each page (text, scanned, mixed) and extract text with word positions.
- **Acceptance:** fixtures of a text PDF, a scanned PDF and a mixed PDF are classified correctly; multi-page text is combined with page numbers preserved.
- [x] Done. Status: 2026-11-30 — `app/ocr/pdf.py` (`validate_pdf`, `extract_pdf`, `classify_document`); tests cover text/scanned/mixed classification and multi-page preservation (`tests/ocr/test_pdf.py`).

### T1.4 OcrEngine interface and Tesseract implementation
- Depends on: T1.3. Spec: s6.4.
- Define `OcrEngine` (input: page image; output: words with text, confidence, bbox). Implement with `pytesseract.image_to_data`. Preprocess with OpenCV: render about 300 DPI, deskew, denoise, binarise. Record engine name and version.
- **Acceptance:** OCR runs only on pages lacking a usable text layer; word confidences normalised to 0 to 1; a degraded-scan fixture yields lower confidences than the clean scan; engine version stored in evidence method.
- [x] Done. Status: 2026-11-30 — `app/ocr/base.py`, `app/ocr/preprocess.py`, `app/ocr/tesseract.py`; `python -m scripts.fetch_tessdata` downloads project-local `eng.traineddata`; OCR runs only on scanned pages and degraded scans score lower than clean scans (`tests/ocr/test_tesseract.py`).

### T1.5 Extraction to canonical schema
- Depends on: T0.2, T1.3, T1.4. Spec: s3.2 (requirements), s7, hard rules 4 and 5.
- Rule-based extractors for header, financial and line-item fields, with an optional LLM extractor behind an interface. Attach confidence, page, bbox and method per field. Implement **source verification**: a critical value must appear (after normalisation) in the page text or OCR words; otherwise it is set to null and flagged `source_verified=false`.
- **Acceptance:** a hallucinated value injected by a stub LLM is rejected as missing; evidence rows written for every critical field; extraction never reads vendor or PO tables.
- [x] Done. Status: 2026-11-30 — `app/extraction/rules.py` (header/financial/line-item extractors), `app/extraction/verify.py` (source verification), `app/extraction/llm.py` (stub-able interface), `app/extraction/extract.py` (assembly + confidence policy); hallucinated proposals are rejected as missing (`tests/extraction/test_extract.py`).

### T1.6 Normalisation
- Depends on: T1.5. Spec: s4.1 (original requirements), s5 notes, s9.1.
- Dates to ISO, numbers (including Indian grouping such as 1,00,000), currency symbols and Rs/INR to a code, units, vendor name cleaning, invoice-number normalisation key (uppercase, strip non-alphanumerics, strip leading zeros in numeric part), tax-inclusive detection. Preserve null vs 0.
- **Acceptance:** tests cover INV-1042, INV 1042 and inv1042 mapping to one key; missing tax stays null; mixed date formats; Indian number formats.
- [x] Done. Status: 2026-11-30 — `app/normalisation/*` modules (day-first dates, two-digit-year pivot, Indian grouping, ISO currency, vendor keys, invoice-number keys, tax-basis detection; `tests/normalisation/test_normalise.py`).

### T1.7 Field validation and GSTIN checks
- Depends on: T1.6. Spec: s3, s5.
- Mandatory-field presence, date sanity, numeric checks, confidence thresholds from policy, GSTIN format and checksum, CGST+SGST vs IGST consistency, internal arithmetic reconciliation with policy rounding allowances.
- **Acceptance:** each failure maps to a reason code from Spec s5; valid and invalid GSTIN tests; arithmetic mismatch reports the exact difference.
- [x] Done. Status: 2026-11-30 — `app/tax/gstin.py`, `app/tax/india.py`, `app/validation/fields.py`; findings carry Spec s5 reason codes (`FIELD_MISSING`, `FIELD_LOW_CONFIDENCE`, `TAX_INVALID`, `ARITHMETIC_MISMATCH`, `DATE_SANE`) resolved from policy severities.

### T1.8 Audit events for the extraction stages
- Depends on: T1.2. Spec: s12 (original requirements).
- Ensure every stage records timestamp, stage, evidence considered (references, not contents), result and failure reason.
- **Acceptance:** a processed fixture has a complete ordered audit trail retrievable by `GET /invoices/{id}/audit`.
- [x] Done. Status: 2026-11-30 — `AuditRepository` writes ordered `audit_events` per stage; `GET /invoices/{id}/audit` returns the chronological trail; audit details record rule ids/reason codes only, never contents.

### M1 Exit gate
- [x] Clean text and scanned fixtures produce canonical JSON with confidences — verified by full pipeline runs over the generated text and scanned PDFs (`tests/pipeline/test_runner.py::test_full_pipeline_runs_to_normalised`, `::test_scanned_fixture_flows_through_the_pipeline`); canonical JSON persisted and reloadable.
- [x] Hallucinated or unverifiable values are treated as missing — LLM proposals and unmatched source text become null with `source_verified=false` (`tests/extraction/test_extract.py::test_hallucinated_value_is_rejected_as_missing`).
- [x] Corrupt and encrypted PDFs fail cleanly with the original preserved — rejection paths store the original under `var/rejected/<sha256>.pdf` and write an audit event (`tests/api/test_upload.py`).
- [x] OCR confidence thresholds calibrated against the scanned fixtures; notes recorded in `docs/ASSUMPTIONS.md`. Gate result: **PASSED (2026-11-30)** — clean/degraded scan comparison performed; policy bands 0.90 (accept) / 0.75 (review) retained from T0.4 and applied after normalised-confidence calibration. Full `pytest`, `ruff check .`, `mypy app`, `lint-imports` green at 183 passing tests.

---

## M2. Evidence and decision engine (about 1 week)

Goal: deterministic decisions with full findings and explanations, including split-invoice and duplicate handling.

### T2.1 Vendor evidence
- Depends on: M1. Spec: s5, s9.
- Alias resolution, status (approved, pending, blocked), tax ID match, bank-detail comparison, vendor-vs-PO vendor comparison. Output facts only.
- **Acceptance:** tests for known alias, unknown vendor, pending, blocked, tax ID conflict, changed bank details. A similar-looking name is never auto-accepted without an alias or exact match.
- [x] Done. Status: 2026-12-01 — `app/evidence/vendors.py` plus `app/contracts/evidence.py` fact bundle; 6 tests pass.
### T2.2 PO candidate search and scoring
- Depends on: T2.1. Spec: s9.2, s4 (policy).
- Exact PO lookup first; otherwise vendor's open POs scored by SKU, description, quantity, unit price, date proximity and total with weights from policy. Persist candidates with score breakdown and selection basis. Apply the minimum score and lead-over-second rule.
- **Acceptance:** ambiguous two-PO fixture yields no auto-selection; an inferred match is labelled `inferred`; no PO number outside the PO table can ever be selected.
- [x] Done. Status: 2026-12-01 — `app/evidence/po_candidates.py`; 3 tests pass.
### T2.3 Duplicate detection
- Depends on: T1.6. Spec: s9.1.
- Compare vendor, normalised invoice number, date, total, currency, PO and file hash against approved and pending-review invoices. Classify exact, likely, number reuse, possible.
- **Acceptance:** INV-1042 vs INV 1042 rescanned (different file hash) is detected; same number with a different amount is flagged as reuse; unrelated invoices are not flagged.
- [x] Done. Status: 2026-12-01 — `app/evidence/duplicates.py`; 3 tests pass.
### T2.4 Reservation ledger and balances
- Depends on: T0.3, T2.2. Spec: s8.3, s8.4.
- Remaining balance equals PO value (and line quantities) minus active and provisional reservations. Lock the PO row in a transaction, compute, reserve. Provisional reservations for NEEDS_REVIEW invoices expire per policy; rejection or reversal releases them.
- **Acceptance:** 60,000 then 40,000 against 1,00,000 both reserve; a further 10,000 sees zero remaining; a **concurrency test** with two simultaneous invoices on one PO shows only one reserves the balance; expiry and release tests.
- [x] Done. Status: 2026-12-01 — `app/evidence/reservations.py`; 4 tests pass, concurrency x20 pass.
### T2.5 Pure decision engine (write tests first)
- Depends on: T2.1 to T2.4. Spec: s5, s9, hard rules 2 and 3.
- Implement `decide(invoice, evidence, policy) -> DecisionResult` with one rule function per rule id. Evaluate all rules; most severe outcome wins. Financial rules recompute the expected total from PO price, invoiced quantity and tax; support tax-inclusive vs exclusive; apply absolute AND percentage tolerances.
- **Acceptance:**
  - [x] Same inputs and policy version always produce an identical result.
  - [x] `app/decision` imports nothing from `app/db`, `app/extraction`, `app/ocr`, `app/api` (import-linter passes).
  - [x] Edge case 4: invoice 11,802 vs expected 11,800 returns APPROVED with variance 2 recorded.
- [x] Done. Status: 2026-12-01 — `app/decision/decide.py`; 4 tests pass.

### T2.6 Explanation generation
- Depends on: T2.5. Spec: s9 (explanation requirements).
- Template-based explanations (no LLM) covering decision, selected PO, vendor result, duplicate result, financial and quantity comparison, tolerance calculation, passed and failed validations, reasons for human intervention.
- **Acceptance:** every finding appears in the explanation; golden-text tests for APPROVED, NEEDS_REVIEW and REJECTED examples.
- [x] Done. Status: 2026-12-01 — `app/decision/explanation.py`.
### T2.7 Evidence-to-decision stage wiring
- Depends on: T2.5, T1.2. Spec: s6.2.
- Pipeline stages gather evidence, call `decide`, persist `decision_runs` and `validation_results`, create or release reservations, write audit events.
- **Acceptance:** all four edge-case fixtures produce the expected decisions end to end; reprocessing creates a new decision run without altering earlier ones.
- [x] Done. Status: 2026-12-01 — `app/pipeline/stages.py` extended with evidence_gathered/decided; 204 tests pass.
### M2 Exit gate
- [x] All reason codes covered by unit tests
- [x] Edge cases 1 to 4 produce expected decisions from fixtures
- [x] Concurrency test passes repeatedly (run 20 times)
- [x] Import-linter confirms layer separation. Gate result: PASS — 2026-12-01.
  `tests/decision/test_reason_codes.py` exercises all 29 Spec s5 codes (29 passed);
  `tests/fixtures/test_edge_cases.py` runs generated PDFs against `fixtures/reference` (5 passed:
  clean text APPROVED, edge 1 NEEDS_REVIEW with null fields, edge 2 60k/40k APPROVED then
  PO_EXHAUSTED, edge 3 rescan flagged duplicate, edge 4 11,802 APPROVED); concurrency test passed
  20/20; `lint-imports` reports 3 contracts kept; full suite 238 passed.

---

## M3. Review workflow (about 1 week)

Goal: a human can resolve uncertain invoices, and every action is audited and passes through the same rules.

### T3.1 Review data endpoints
- Depends on: M2. Spec: s10.
- `GET /invoices/{id}` returns full result: fields with confidence, lines, vendor result, PO candidates, financial analysis, duplicate analysis, validation summary, decision, explanation. `GET /invoices/{id}/file` serves the original PDF.
- **Acceptance:** response contains every required section; low-confidence fields are flagged; access requires authentication.
- [x] Done. Status: 2026-12-01 — `app/api/review.py` + `app/review/payload.py`; 4 tests pass.

### T3.2 Corrections and re-run
- Depends on: T3.1. Spec: hard rule 8.
- `POST /invoices/{id}/corrections` creates a new extraction version (`source=human_correction`), re-runs normalisation, evidence and decision, and records before and after in `review_actions` and `audit_events`. A reason is mandatory.
- **Acceptance:** original machine extraction remains unchanged and retrievable; a correction that creates a duplicate or breaks a rule is still caught by the engine.
- [x] Done. Status: 2026-12-01 — `app/review/corrections.py`; 3 tests pass.

### T3.3 PO selection and resolution
- Depends on: T3.2. Spec: s10.
- `select-po` and `resolution` (approve, reject, request information) with mandatory reasons. Roles `reviewer` and `approver`; a configurable amount threshold requires a second approver; no self-approval of one's own corrections. Overrides never bypass hard rejections such as `VENDOR_BLOCKED` without an explicit approver override that is audited.
- **Acceptance:** permission tests for each role and the threshold; approving releases or converts the provisional reservation; rejecting releases it.
- [x] Done. Status: 2026-12-01 — `app/review/po_selection.py`, `app/review/resolution.py`; 7 tests pass.

### T3.4 Reviewer screen
- Depends on: T3.1. Spec: s10.
- UI: PDF beside extracted fields, low-confidence highlighting, PO candidates with score breakdowns, line-item and amount comparison tables, failed rules, correction form, resolution form.
- **Acceptance:** a reviewer can resolve edge case 1 (scanned invoice) and edge case 3 (duplicate) end to end using only the UI.
- [x] Done. Status: 2026-12-01 — `app/api/ui.py` + `app/api/templates/*.html`; 2 tests pass.

### M3 Exit gate
- [x] Edge cases 1 and 3 resolvable end to end
- [x] Every human action present in `review_actions` and `audit_events`
- [x] Permission and threshold tests pass. Gate result: PASS — 2026-12-01.
  Full suite 255 passed; `pytest`, `ruff check .`, `mypy app`, `lint-imports` and the Alembic
  round-trip (0001 -> 0003 -> base -> head) all green.

---

## M4. Dashboard, hardening and metrics (3 to 5 days)

### T4.1 Result page and audit viewer
- Depends on: M3. Spec: s10.
- Show all required sections (invoice details, line items, PO matching, vendor validation, financial analysis, duplicate analysis, validation summary, decision, explanation, audit trail) and a link to the original PDF.
- **Acceptance:** each section renders for APPROVED, NEEDS_REVIEW and REJECTED fixtures; three-way matching is displayed as "not implemented".
- [x] Done. Status: 2026-12-01 — `GET /invoices` filtered list ([listing.py](file:///home/satvik/Documents/VeriPay/app/review/listing.py), [review.py](file:///home/satvik/Documents/VeriPay/app/api/review.py)), `audit_events`/`file_url`/`three_way_matching` in [payload.py](file:///home/satvik/Documents/VeriPay/app/review/payload.py), `GET /invoices/{id}/result` + filterable dashboard & audit viewer templates; 10 tests pass (`test_result_and_list.py` + `test_review_ui.py`), `ruff`, `mypy`, `lint-imports` clean.
  Commit `9c92024`.

### T4.2 Error handling and recovery
- Depends on: T1.2.
- Clear processing errors, input preserved on any failure, retry from the failed stage, no lost invoices.
- **Acceptance:** fault-injection tests per stage leave the invoice in a recoverable state with an audit event.
- [x] Done. Status: 2026-12-01 — `STAGE_ERROR_CODES` and `reprocess_from_stage` in
  [runner.py](file:///home/satvik/Documents/VeriPay/app/pipeline/runner.py); scrubbed
  `last_error` carries the code and exception class only; `POST /invoices/{id}/reprocess`,
  reviewer-screen **Retry failed stage**, and `tests/pipeline/test_recovery.py` fault-inject every
  stage plus `tests/api/test_reprocess.py`; originals stay byte-identical and all 305 tests pass.
  Commit `9c92024`.

### T4.3 Security basics
- Depends on: T3.3. Spec: s13 (original requirements), hard rule 11.
- Authentication and roles, upload validation, encryption at rest where feasible, log scrubbing, retention note in README.
- **Acceptance:** a test scans logs from a full fixture run and finds no invoice text, amounts or vendor names.
- [x] Done. Status: 2026-12-01 — HMAC-SHA256 signed expiring `HttpOnly` cookies and bearer auth
  on ingestion/audit/list/reprocess in [auth/__init__.py](file:///home/satvik/Documents/VeriPay/app/auth/__init__.py);
  security headers; [logging.py](file:///home/satvik/Documents/VeriPay/app/logging.py) scrubbing
  filter; optional Fernet encryption at rest in [storage.py](file:///home/satvik/Documents/VeriPay/app/storage.py);
  `SECRET_KEY`/`SESSION_TTL_SECONDS`/`STORAGE_ENCRYPTION_KEY`/`RETENTION_DAYS` documented in
  `.env.example` and README; `tests/security/test_security_basics.py` (15 tests).
  Commit `9c92024`.

### T4.4 Fixture completion and metrics
- Depends on: M2. Spec: s11.
- Produce all fixture PDFs (text, scanned, degraded, edge cases) and a script `scripts/run_fixtures.py` that prints actual vs expected decisions and reason codes, and reports: false approval rate, critical-field extraction accuracy, PO match accuracy, duplicate precision and recall, auto-approval rate, review rate, average processing time.
- **Acceptance:** false approval rate on the fixtures is zero; any failing fixture is listed with the cause.
- [x] Done. Status: 2026-12-01 — all 16 Spec s11 files populated (`"stub": false`,
  `expected_canonical`), 16 corpus descriptors added, 39 labelled documents total;
  [run_fixtures.py](file:///home/satvik/Documents/VeriPay/scripts/run_fixtures.py) runs an isolated
  temp DB/storage and reports all eight metrics; [METRICS.md](file:///home/satvik/Documents/VeriPay/docs/METRICS.md)
  shows **0.00% false approval rate** with 100% critical-field, PO-match, duplicate and financial
  accuracy; `tests/fixtures/test_all_fixtures.py` covers the full run and metric maths.
  Commit `9c92024`.

### T4.5 Demo script
- Depends on: T4.1, T4.4.
- `docs/DEMO.md`: happy path plus the four edge cases, with commands and expected outcomes.
- **Acceptance:** following the script on a clean checkout reproduces the expected results.
- [x] Done. Status: 2026-12-01 — [DEMO.md](file:///home/satvik/Documents/VeriPay/docs/DEMO.md)
  covers setup, happy path, edge cases 1–4, retry/reprocess, security checks, metrics and the
  fixture inventory; `scripts/export_fixtures.py` materialises the PDFs for manual upload.
  Commit `9c92024`.

### T4.6 Reviewer interface polish and drop-in upload
- Depends on: T3.4, T4.1.
- Make the queue and case workbench usable at desk and phone widths; add a single-file drag-and-drop
  intake that runs the pipeline and opens the case.
- **Acceptance:** the queue and review pages render at 1280×720 and 390×844; a dropped PDF is
  decided and opened; a non-PDF is refused without creating an invoice; role gating and the stage
  rail mirror the server rules; every existing UI assertion still passes.
- [x] Done. Status: 2026-12-02 — "security print" design system with self-hosted OFL fonts in
  [app/api/static/](file:///home/satvik/Documents/VeriPay/app/api/static) (`app.css`, `app.js`,
  `fonts/`); queue rewrite with drop zone, decision mix, search/paging and mobile cards;
  case workbench with findings first, stage rail, confidence meters, correction and PO dialogs,
  audit timeline and a role-aware sticky resolution bar; `POST /review/upload` in
  [ui.py](file:///home/satvik/Documents/VeriPay/app/api/ui.py) authenticates by cookie, calls
  `receive_invoice(actor=…)` then `run_invoice(reset_stale=False)`; `counts`/`q` added to
  [listing.py](file:///home/satvik/Documents/VeriPay/app/review/listing.py);
  `tests/api/test_ui_upload.py` (5 tests) plus additive rail/count/search assertions; 312 tests
  pass and `ruff`, `mypy`, `lint-imports` are clean.

### M4 Exit gate
- [x] Full fixture run passes and the metrics report is saved to `docs/METRICS.md`
- [x] False approval rate reported (target zero)
- [x] Demo rehearsed from a clean checkout. Gate result: PASS — 2026-12-01.
  Full suite 305 passed; `python -m scripts.run_fixtures --write-report docs/METRICS.md` exits 0
  with 39/39 documents passing and a 0.00% false approval rate; `ruff`, `mypy` and `lint-imports`
  are clean. Commit `9c92024`.

---

## M5. Optional extensions (only after M4 is stable and the owner approves)

- [ ] T5.1 Batch upload
- [ ] T5.2 Email ingestion
- [ ] T5.3 PaddleOCR engine behind `OcrEngine`; compare against Tesseract on scanned fixtures, adopt only if it reduces wrong-but-confident fields
- [ ] T5.4 Notifications
- [ ] T5.5 Three-way matching design (requires goods-receipt data; do not claim implemented without it)

---

## Task dependency summary

`M0 -> M1 -> M2 -> M3 -> M4 -> M5`

Critical path: T0.2 (schema) -> T1.5 (extraction) -> T2.5 (decision engine). T3.4 (reviewer screen) may start against mocked decision output once T2.5's `DecisionResult` shape is fixed.
