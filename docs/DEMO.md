# VeriPay Demo Script

A reproducible walkthrough on a clean checkout: the happy path, the four Spec s11 edge cases,
the result/audit viewer, review resolution and the metrics run. It recommends and records
decisions only — it never releases money.

---

## One-command showcase

For a quick, repeatable demo of the whole pipeline, run:

```bash
python -m scripts.demo
```

The script generates 17 mock invoices in `var/demo/pdfs/` (native text, a two-page invoice, a
different letterhead layout, image-only scans, split-PO slices, a duplicate pair, blocked/pending
vendors, a closed and a cancelled PO, a credit note and a corrupt file), creates an isolated
database and storage under `var/demo/`, loads the reference vendors and POs, and runs every PDF
through intake, OCR, extraction, normalisation, evidence and the deterministic decision engine.

It prints one line per document and writes:

- `var/demo/report.md` — the decision table, extracted fields and audit trails;
- `var/demo/report.json` — the same result for tooling.

The command exits non-zero if any document misses its expected decision or reason codes. It leaves
the database in place; add `--serve` to open the reviewer UI immediately:

```bash
python -m scripts.demo --serve          # http://localhost:8000/login
```

Sign in with `reviewer` / `reviewer-token` (or the tokens in your `AUTH_TOKENS`). The queue at
`/review` contains every generated case. Re-running the script starts from a clean demo database;
the development database and the manual walkthrough below are untouched.

The letterhead, two-page and duplicate-pair builders live in `scripts/demo_invoices.py`; the
remaining documents reuse the labelled fixture builders so the expected outcomes stay aligned with
the metrics run.

---

## 0. Setup (one terminal, from the repository root)

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

cp .env.example .env
```

For a single-node demo, point the app at SQLite. Replace the `DATABASE_URL` line in `.env`:

```dotenv
DATABASE_URL=sqlite+aiosqlite:///./veripay_demo.db
SECRET_KEY=demo-only-change-me
SESSION_TTL_SECONDS=28800
RETENTION_DAYS=2555
AUTH_TOKENS=reviewer:reviewer:reviewer-token,approver:approver:approver-token,approver2:approver:approver2-token
```

```bash
alembic upgrade head
python -m scripts.load_fixtures
python -m scripts.fetch_tessdata        # only needed if tessdata/ is empty
python -m scripts.export_fixtures --output var/demo
```

`export_fixtures` writes every synthetic PDF (Spec fixtures plus the extended corpus) into
`var/demo/`. Nothing binary is committed to the repository.

Start the API and leave it running:

```bash
uvicorn app.api.main:app --port 8000
```

In a second terminal, activate the same virtual environment. The helper below uploads one PDF with
the demo bearer token and drains the queue:

```bash
TOKEN=reviewer-token

upload () {
  curl -sS \
    -H "Authorization: Bearer $TOKEN" \
    -F "file=@$1;type=application/pdf" \
    http://localhost:8000/invoices
}

drain () { python -m scripts.run_worker; }
```

Both return JSON; the upload response contains `invoice_id`. Keep the ids as you go.

---

## 1. Happy path — clean text, exact PO

```bash
upload var/demo/clean_text_exact_po.pdf
drain
```

Expected: `APPROVED`, reason code `ALL_CHECKS_PASSED`. Open
`http://localhost:8000/review/<invoice_id>` and check:

- **Original document** renders the preserved PDF; page links jump to the source page.
- The decision stamp reads **Approved**, with the canonical `APPROVED` code and policy version in
  small print.
- The stage rail marks all seven stages done, from **Received** to **Decision**.
- **Findings** says nothing is flagged.
- **Extracted fields** show `INV-1042`, `2026-11-15`, `PO-50021`, `INR`, `59000.00`, each with a
  confidence meter and a source check.
- **PO candidates** show `PO-50021` selected with basis `exact`.
- **Financial analysis** shows the 50,000 subtotal, 9,000 tax and 59,000 total.
- **Validation summary** has failed count 0.
- **Audit trail** ends with the `decided` stage.

The result-only view is at `http://localhost:8000/invoices/<invoice_id>/result`; the raw audit
trail is `GET /invoices/<invoice_id>/audit` with the bearer token.

### From the browser — drop-in upload

The queue is also the intake desk. Sign in at `http://localhost:8000/login` as
`reviewer` / `reviewer-token`, open `/review`, then drag a PDF onto **Drop a PDF invoice here**
(or use **Choose a PDF**). The file is typed, read, checked and decided in the request, and the
browser opens its case when the pipeline finishes. A non-PDF, an empty file or a file over the
intake limit is refused before an invoice row is created.

The same page shows the decision mix for the current filter, a **Work the N awaiting review**
shortcut, search by invoice number / vendor / id, 25-row paging, and one card per invoice at phone
width. The interface ships its own OFL fonts under `app/api/static/fonts/`, so it needs no network.

---

## 2. Edge case 1 — scanned, partly unreadable

```bash
upload var/demo/scanned_partly_unreadable.pdf
drain
```

Expected: `NEEDS_REVIEW` with `FIELD_MISSING`, `FIELD_LOW_CONFIDENCE`, `PO_NOT_FOUND` and
`VENDOR_UNKNOWN`. Unreadable values are **null**, never invented.

Resolve it in the UI:

1. Log in at `http://localhost:8000/login` as `reviewer` / `reviewer-token`.
2. Open the invoice from `/review`. **Findings** lists the missing and low-confidence fields first.
3. Use **Correct** beside each missing field, or open **Advanced — correct a field with raw JSON**
   and submit:

   ```json
   {"vendor.name":"ABC Supplies Pvt Ltd","invoice_number":"INV-2042","invoice_date":"2026-11-15","currency":"INR","grand_total":"59000.00","po_number":"PO-50021"}
   ```

   with reason `demo: completed fields from the source document`.

4. The correction creates a **new extraction version**, re-runs evidence and the decision
   engine, and appends audit events. The page should now show `APPROVED`.
5. Optionally log in as `approver` / `approver-token` and record the resolution with the sticky
   **Approve** button and a reason. The bar explains why approval is unavailable when the role,
   self-correction, two-approver threshold or a rejected decision blocks it. The recorded status
   becomes `approved`; no payment is released.

---

## 3. Edge case 2 — split PO (reservation ledger)

Upload in order and drain after each one:

```bash
upload var/demo/split_po_100000_invoice_a.pdf   # 60,000
drain
upload var/demo/split_po_100000_invoice_b.pdf   # 40,000
drain
upload var/demo/split_po_100000_invoice_c.pdf   # 10,000
drain
```

Expected:

| Invoice | Decision | Reason |
| --- | --- | --- |
| A (60,000) | APPROVED | `ALL_CHECKS_PASSED` |
| B (40,000) | APPROVED | `ALL_CHECKS_PASSED` |
| C (10,000) | NEEDS_REVIEW | `PO_EXHAUSTED`, `QTY_EXCEEDS_REMAINING` |

The PO balance is now fully reserved. Try uploading C first on a fresh database to see the
inverse order; exactly one of the invoices consumes the balance.

---

## 4. Edge case 3 — duplicate rescan

Upload the original and then the rescan:

```bash
upload var/demo/duplicate_rescan_original.pdf
drain
upload var/demo/duplicate_rescan.pdf
drain
```

Expected: the original is `APPROVED`; the rescan is `REJECTED` with `DUPLICATE_CONFIRMED` (the
number `INV 1042` normalises to the same key as `INV-1042`).

Resolve it as a human: log in as `approver` / `approver-token`, open the rejected invoice, and use
**Resolution → Reject** with reason `demo: duplicate of the earlier invoice`. Rejection releases
the provisional reservation; the audit trail records the human action.

---

## 5. Edge case 4 — tax-inclusive variance

```bash
upload var/demo/tax_inclusive_variance.pdf
drain
```

Expected: `APPROVED` with `ALL_CHECKS_PASSED`. The PO is 10,000 + 1,800 tax = 11,800 and the
invoice is 11,802. The 2-rupee variance is inside the policy's absolute (50) and percentage
(0.5%) tolerances and is explained in **Financial analysis**. This is the only fixture where a
non-zero amount variance is allowed.

---

## 6. Failure and recovery (T4.2)

Any stage failure preserves the original PDF, writes a failed audit event and a stage-specific
operational code (`INTAKE_FAILED`, `OCR_FAILED`, `EXTRACTION_FAILED`, `NORMALISATION_FAILED`,
`EVIDENCE_FAILED`, `DECISION_FAILED`). The error summary contains the exception class only — never
invoice content.

The reviewer screen shows the failed stage and a **Retry failed stage** button. The JSON
equivalent is:

```bash
curl -sS -X POST \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"stage":"failed"}' \
  http://localhost:8000/invoices/<invoice_id>/reprocess
```

Retrying resumes from the failed stage; earlier stages stay `done`.

---

## 7. Security checks

```bash
# Unauthenticated sensitive calls are rejected.
curl -i http://localhost:8000/invoices

# Every response carries hardening headers.
curl -i http://localhost:8000/health | grep -iE 'x-content-type|x-frame|referrer'

# Corrupt or encrypted uploads fail at intake and are preserved under var/rejected/.
curl -sS -H "Authorization: Bearer $TOKEN" \
  -F "file=@var/demo/corrupt_or_encrypted.pdf;type=application/pdf" \
  http://localhost:8000/invoices
```

The browser session is an HMAC-SHA256 signed, expiring, `HttpOnly` cookie. Logs carry ids,
stages, actors, results and reason codes only; `app.logging.LogScrubbingFilter` is defence in
depth against invoice content reaching a handler.

Optional encryption at rest: install `cryptography`, set a Fernet key in
`STORAGE_ENCRYPTION_KEY`, and new PDFs are stored encrypted. Without the package the app refuses
to start storing when a key is configured rather than silently writing plaintext.

---

## 8. Metrics run

```bash
python -m scripts.run_fixtures
python -m scripts.run_fixtures --write-report docs/METRICS.md
```

The runner uses an isolated temporary SQLite database and temporary storage, regenerates every
PDF, prints actual vs expected decisions/reason codes, and reports the eight metrics. It exits
non-zero on any fixture failure or any false approval.

Current baseline (39 labelled documents):

| Metric | Value |
| --- | --- |
| False approval rate | 0.00% |
| Critical-field extraction accuracy | 100.00% |
| PO match accuracy | 100.00% |
| Duplicate precision | 100.00% |
| Duplicate recall | 100.00% |
| Financial calculation accuracy | 100.00% |
| Auto-approval rate | 33.33% |
| Review rate | 53.85% |

The detailed per-document table is committed in [`docs/METRICS.md`](METRICS.md).

---

## 9. Fixture inventory

| Demo file | Scenario | Expected |
| --- | --- | --- |
| `clean_text_exact_po.pdf` | Happy path | APPROVED |
| `scanned_partly_unreadable.pdf` | Edge case 1 | NEEDS_REVIEW |
| `split_po_100000_invoice_{a,b,c}.pdf` | Edge case 2 | APPROVED, APPROVED, NEEDS_REVIEW |
| `duplicate_rescan_original.pdf` / `duplicate_rescan.pdf` | Edge case 3 | APPROVED / REJECTED |
| `tax_inclusive_variance.pdf` | Edge case 4 | APPROVED (variance 2) |
| `missing_invoice_number.pdf` | Completeness | NEEDS_REVIEW |
| `ambiguous_po.pdf` | Ambiguous matching | NEEDS_REVIEW |
| `amount_above_po.pdf` | High variance | NEEDS_REVIEW |
| `blocked_vendor.pdf` | Blocked vendor | REJECTED |
| `cancelled_po.pdf` | Cancelled PO | REJECTED |
| `bundled_line_items.pdf` | Aggregate matching | APPROVED |
| `changed_bank_details.pdf` | Fraud control | NEEDS_REVIEW |
| `credit_note.pdf` | Unsupported document type | NEEDS_REVIEW |
| `invalid_gstin.pdf` | GST checksum | NEEDS_REVIEW |
| `corrupt_or_encrypted.pdf` | Input validation | Clear intake failure |
| `concurrent_invoice_{a,b}.pdf` | Concurrent reservation | APPROVED / NEEDS_REVIEW |

The extended corpus adds 19 more labelled documents covering zero tax, pending and unknown
vendors, currency and tax-id mismatches, closed POs, quantity overruns, arithmetic errors,
duplicate number reuse, leading zeros, clean and degraded scans, and tolerance boundaries.
