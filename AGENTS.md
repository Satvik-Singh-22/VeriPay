# VeriPay — Agent & Coding Guidelines

## Start here

- `docs/INVOICE_SYSTEM_SPEC.md` is the source of truth; `docs/MILESTONES.md` holds task order,
  acceptance criteria and progress. If they conflict, the spec wins — record it in
  `docs/ASSUMPTIONS.md`.
- Work one task at a time in dependency order, tests first. Never weaken, skip or delete a test to
  make it pass. When a task is done, tick it and fill the status line in `docs/MILESTONES.md`.
- `GEMINI.md` mirrors the hard rules below; keep the two files in sync.

## Hard rules (Spec section 1 — non-negotiable)

1. The system **recommends and records** a decision. It never releases or triggers payments.
2. The **decision engine is deterministic**: a pure function of (canonical invoice, evidence, policy).
   No DB access, network, clock or randomness inside it.
3. **Extraction and decision logic never import each other.** They communicate only through the
   persisted, versioned canonical invoice record.
4. An LLM (if used) may appear only in extraction, and optionally as a PO-candidate suggester.
   It **cannot** produce a PO number that is not in the PO table, and it **never** sets a decision.
5. Every extracted critical value must be **verified against the source text** (found verbatim after
   normalisation in the native text or OCR output). Values failing this check are treated as missing.
6. **Never invent missing data.** Missing means null, and a legitimately stated zero is 0.
   Null tax is not zero tax.
7. When uncertain, **prefer NEEDS_REVIEW over APPROVED**. The false approval rate is the most
   important metric.
8. Human corrections create a **new extraction version** (never edit in place) and re-run
   normalisation, evidence gathering and the decision engine. Overrides go through the same rules.
9. Every pipeline stage and every human action writes an **audit event**.
10. All thresholds and per-rule severities live in a **versioned policy file**, not in code.
11. Do not log invoice contents. Log ids, stages and reason codes only.

## Commands

```bash
source .venv/bin/activate   # required: the scaffold test shells out to `lint-imports` via PATH
pytest                      # all tests (also runs import-linter + Alembic round-trip)
pytest tests/policy/test_loader.py::test_load_default_policy_matches_spec_defaults  # one test
ruff check .
mypy app                    # strict; only `app` is type-checked
lint-imports
alembic upgrade head
python -m scripts.load_fixtures
uvicorn app.api.main:app --reload
```

`asyncio_mode = "auto"` is enabled, so async tests do not need a marker.

## Current state (2026-12-02)

- M0–M4 are complete; the M4 exit gate passed with a 0.00% false approval rate over 39 labelled
  documents. T4.6 refreshed the reviewer interface and added drop-in upload; 312 tests pass.
- The API exposes `POST /invoices`, `GET /invoices`, `GET /invoices/{id}`,
  `GET /invoices/{id}/audit`, `GET /invoices/{id}/result`, `GET /invoices/{id}/file` and
  `POST /invoices/{id}/reprocess`; the pipeline runs typed → text_extracted → fields_extracted →
  normalised → evidence_gathered → decided via the DB-backed job queue (`app/pipeline/`).
- The reviewer UI lives at `/login` and `/review`. `GET /review` supports `q`, `status`,
  `decision`, `vendor`, `date_from`, `date_to` and `page`; `POST /review/upload` (cookie auth)
  accepts one PDF, runs `receive_invoice(actor=…)` then `run_invoice(reset_stale=False)` and
  redirects to `/review/{id}`. `app/api/static/` holds `css/app.css`, `js/app.js` and self-hosted
  OFL fonts; `app/api/main.py` mounts `/static`.
- Ingestion, listing, audit and reprocessing require authentication (`Authorization: Bearer` or the
  signed browser session). Logs are scrubbed, security headers are set, and storage can optionally
  be encrypted at rest.
- `app/extraction`, `app/normalisation`, `app/ocr`, `app/tax`, `app/validation`, `app/evidence`,
  `app/decision`, `app/review` and the API are implemented.
- Reference data lives in `fixtures/reference/` (four CSVs) and is loaded with
  `python -m scripts.load_fixtures`; fixture PDFs are generated on the fly by the helpers in
  `tests/support/fixtures.py`.
- `scripts/run_fixtures.py` runs the 16 Spec s11 fixtures plus the 16-file corpus against an
  isolated database and writes `docs/METRICS.md`; `scripts/export_fixtures.py` materialises the
  PDFs for the walkthrough in `docs/DEMO.md`.
- Tesseract English data is fetched into the project-local `tessdata/` via
  `python -m scripts.fetch_tessdata`.

## Gotchas

- **Schema codegen:** after editing `app/contracts/invoice.py`, run
  `python -m app.contracts.invoice`. A test asserts that
  `app/contracts/invoice.schema.json` matches the model.
- **Policy:** thresholds and severities belong in `policy/policy.yaml`, never code. Bump
  `policy_version` when content changes — `publish_policy_version` rejects the same version with
  different YAML. `get_active_policy()` caches per resolved path; tests call `clear_policy_cache()`.
- **DB:** `DATABASE_URL` comes from the environment or `.env` (default
  `sqlite+aiosqlite:///./veripay_dev.db`). SQLite WAL and `foreign_keys=ON` are wired only in
  `app/db/session.py`; tests that build their own engine must register
  `_configure_sqlite_connection`.
- **Alembic:** the env is async and ignores `alembic.ini`'s placeholder URL — it resolves
  `DATABASE_URL`, then app settings. Migrations must work on SQLite (batch mode) and PostgreSQL.
- **Import contracts:** `app.decision` must not import `app.db`, `app.extraction`, `app.ocr` or
  `app.api`; `app.extraction` must not import `app.decision` or `app.evidence`; the neutral
  `app.contracts` package must not import any application layer. Defined in both `.importlinter`
  and `pyproject.toml`; a violation fails `pytest` and `lint-imports`.
- **Null vs 0:** null means not stated; 0 means a stated zero. This applies to tax, discount,
  shipping and quantities — never coerce one into the other.
- **Reference importers:** `app/db/importers.py` upserts by natural key and reports bad rows
  instead of dropping them. Excel sheets are `vendors`, `vendor_aliases`, `purchase_orders`,
  `po_lines`; `allowed_currencies` uses a pipe separator. See `docs/ASSUMPTIONS.md`.
- **Static assets:** `app/api/static/` is mounted at `/static`; templates link `css/fonts.css` and
  `css/app.css`. Keep the interface offline — no CDN — and leave the OFL licence files beside the
  self-hosted woff2 fonts. The upload form, correction form and resolution form must still work
  without `js/app.js`.

## Ambiguity

Choose the conservative behaviour (prefer NEEDS_REVIEW over APPROVED) and add a row to
`docs/ASSUMPTIONS.md`.
