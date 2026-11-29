# Invoice Processing System: Agent-Ready Project Specification

This file is the single source of truth for building the system. It consolidates the requirements, the settled policy decisions, the architecture, the data model, the API, the test plan and the build plan. Coding agents should read it in full before starting and treat the **Hard rules** (section 1) as non-negotiable.

---

## 0. How to use this file with agents

- Give every agent this file plus the specific task from section 12 (Task backlog).
- Work milestone by milestone (M0 to M4). Do not start a milestone until the previous one's exit criteria pass.
- Each task lists acceptance criteria. A task is done only when its tests pass.
- If a requirement is ambiguous, choose the more conservative behaviour (prefer NEEDS_REVIEW over APPROVED) and record the assumption in `docs/ASSUMPTIONS.md`.
- Do not change a decision in section 3 (Settled decisions) without the project owner's approval.

---

## 1. Hard rules

1. The system **recommends and records** a decision. It never releases or triggers payments.
2. The **decision engine is deterministic**: a pure function of (canonical invoice, evidence, policy). No DB access, network, clock or randomness inside it.
3. **Extraction and decision logic never import each other.** They communicate only through the persisted, versioned canonical invoice record.
4. An LLM (if used) may appear only in extraction, and optionally as a PO-candidate suggester. It **cannot** produce a PO number that is not in the PO table, and it **never** sets a decision.
5. Every extracted critical value must be **verified against the source text** (found verbatim after normalisation in the native text or OCR output). Values failing this check are treated as missing.
6. **Never invent missing data.** Missing means null, and a legitimately stated zero is 0. Null tax is not zero tax.
7. When uncertain, **prefer NEEDS_REVIEW over APPROVED**. The false approval rate is the most important metric.
8. Human corrections create a **new extraction version** (never edit in place) and re-run normalisation, evidence gathering and the decision engine. Overrides go through the same rules.
9. Every pipeline stage and every human action writes an **audit event**.
10. All thresholds and per-rule severities live in a **versioned policy file**, not in code.
11. Do not log invoice contents. Log ids, stages and reason codes only.

---

## 2. Objective and scope

Build an end-to-end accounts-payable system that accepts a vendor invoice PDF, extracts and validates it, matches it to a purchase order (PO), applies business rules and produces an explainable decision with a full audit trail.

### 2.1 Decisions

| Decision | Meaning |
| --- | --- |
| APPROVED | All validations pass and business rules are satisfied. |
| NEEDS_REVIEW | The system cannot confidently approve or reject. A human must act. |
| REJECTED | A deterministic policy violation or invalid condition prevents processing. |

### 2.2 In scope (v1)

PDF upload; native text extraction with OCR fallback; structured extraction with per-field confidence and source verification; normalisation; vendor, PO and duplicate checks; split-invoice tracking through a reservation ledger; deterministic decision engine; templated explanations; audit trail; minimal reviewer screen (view PDF beside fields, correct fields, select PO, approve/reject with reason).

### 2.3 Later / out of scope for v1

Email ingestion, batch upload (v1.1), advanced matching models, ERP integration, three-way matching against goods receipts (must be shown as "not implemented"), FX conversion, tax regimes other than India GST, notifications and analytics, multiple POs on one invoice (routes to NEEDS_REVIEW).

---

## 3. Settled decisions

| Topic | Decision |
| --- | --- |
| Tax regime | India GST. Validate GSTIN format and checksum, CGST+SGST vs IGST consistency. Tax logic sits behind a tax-rule interface so other regimes can be added later. |
| Currency | Invoice currency must equal PO currency, otherwise NEEDS_REVIEW. No conversion in v1. Default currency INR. |
| OCR engine | **Tesseract** (local, open source), behind an `OcrEngine` interface so PaddleOCR can be added later if scanned fixtures show wrong-but-confident fields. |
| Reject vs review | REJECTED only when a fact is deterministic and no correction of extraction could make the invoice valid. Everything else is NEEDS_REVIEW. |
| Rule evaluation | All rules are evaluated (no short-circuit). Final decision is the most severe outcome: REJECTED over NEEDS_REVIEW over APPROVED. |
| Exhausted or over-balance PO | NEEDS_REVIEW (a company wanting hard rejection changes that rule's severity in policy). |
| Pending-review invoices and PO balance | **Assumption (confirm with owner):** a NEEDS_REVIEW invoice holds a provisional reservation with an expiry (default 14 days). Rejection or human reversal releases it. |
| Persistence | A real database (PostgreSQL preferred, SQLite with WAL and explicit transactions acceptable for a single-node demo). Spreadsheets are import formats only. |
| Document types | Only standard invoices are processed. Credit notes, debit notes, advances and other documents route to NEEDS_REVIEW. |
| Deadline | **Open.** The plan assumes about five weeks with one to two developers. Adjust when confirmed. |

---

## 4. Policy defaults (`policy.yaml`)

All values are defaults and configurable. Amounts are in the PO currency. For auto-approval, both the absolute AND percentage conditions must hold.

```yaml
policy_version: 1

confidence:
  accept_at_or_above: 0.90        # accepted
  review_band_low: 0.75           # 0.75-0.90: accepted but flagged; any critical field here forces NEEDS_REVIEW
  # below 0.75: treated as missing
  critical_fields:
    - vendor_name
    - invoice_number
    - invoice_date
    - currency
    - grand_total
    - po_number        # only when present on the invoice
    - line_items.quantity
    - line_items.line_total

tolerances:
  invoice_total_vs_expected:
    auto_approve_abs: 50
    auto_approve_pct: 0.5
  unit_price_vs_po:
    auto_approve_abs: 1
    auto_approve_pct: 0.5
  line_arithmetic_abs: 1           # qty * price vs line total, per line
  invoice_arithmetic_abs: 5        # components vs declared total
  quantity_over_remaining_pct: 0   # configurable per item class
  cumulative_over_po_value: 0

po_matching:
  min_score: 0.80
  min_lead_over_second: 0.15
  weights:                         # tune using fixtures; log the breakdown
    sku: 0.30
    description: 0.20
    quantity: 0.15
    unit_price: 0.15
    date_proximity: 0.05
    total_amount: 0.15

duplicates:
  invoice_number_normalisation: [uppercase, strip_non_alphanumeric, strip_leading_zeros_in_numeric_part]
  consider_states: [approved, pending_review]

reservations:
  provisional_for_review: true
  provisional_expiry_days: 14

rules:                             # severity per rule id: review | reject
  VENDOR_BLOCKED: reject
  PO_CANCELLED: reject
  DUPLICATE_CONFIRMED: reject
  # all others default to review
```

---

## 5. Decision matrix and reason codes

| Condition | Decision | Reason code |
| --- | --- | --- |
| File corrupt, encrypted or not a PDF | REJECTED (intake failure; clear error, original preserved) | INPUT_UNREADABLE_FILE |
| PDF readable but extraction empty or very poor | NEEDS_REVIEW | EXTRACTION_FAILED |
| Mandatory field missing | NEEDS_REVIEW | FIELD_MISSING |
| Critical field below confidence threshold, or failed source verification | NEEDS_REVIEW | FIELD_LOW_CONFIDENCE |
| Document is not a standard invoice | NEEDS_REVIEW | DOC_TYPE_UNSUPPORTED |
| Vendor not in master | NEEDS_REVIEW | VENDOR_UNKNOWN |
| Vendor status pending approval | NEEDS_REVIEW | VENDOR_PENDING |
| Vendor status blocked or suspended | REJECTED | VENDOR_BLOCKED |
| Invoice vendor differs from PO vendor (after alias resolution) | NEEDS_REVIEW | VENDOR_PO_MISMATCH |
| Vendor tax ID conflicts with master | NEEDS_REVIEW | VENDOR_TAXID_MISMATCH |
| Bank details differ from master | NEEDS_REVIEW | BANK_DETAILS_CHANGED |
| No PO found | NEEDS_REVIEW | PO_NOT_FOUND |
| Multiple plausible POs (top two within margin) | NEEDS_REVIEW | PO_AMBIGUOUS |
| Multiple POs referenced on one invoice | NEEDS_REVIEW | PO_MULTIPLE_REFERENCED |
| PO cancelled | REJECTED | PO_CANCELLED |
| PO closed | NEEDS_REVIEW | PO_NOT_OPEN |
| PO fully invoiced | NEEDS_REVIEW | PO_EXHAUSTED |
| Currency differs from PO | NEEDS_REVIEW | CURRENCY_MISMATCH |
| Exact duplicate (same vendor, normalised invoice number, same amount) already approved or pending | REJECTED | DUPLICATE_CONFIRMED |
| Likely duplicate (different file hash; same vendor, amount, date; similar number) | NEEDS_REVIEW | DUPLICATE_LIKELY |
| Same vendor and invoice number but different amount or date | NEEDS_REVIEW | INVOICE_NUMBER_REUSED |
| GST validation failure (GSTIN invalid, tax split inconsistent) | NEEDS_REVIEW | TAX_INVALID |
| Invoice arithmetic does not reconcile beyond rounding | NEEDS_REVIEW | ARITHMETIC_MISMATCH |
| Variance outside auto-approve band | NEEDS_REVIEW | AMOUNT_VARIANCE |
| Variance far outside the band (possible overbilling) | NEEDS_REVIEW, high severity flag | AMOUNT_VARIANCE_HIGH |
| Invoiced quantity exceeds remaining PO quantity | NEEDS_REVIEW | QTY_EXCEEDS_REMAINING |
| Invoice total exceeds remaining PO balance | NEEDS_REVIEW | AMOUNT_EXCEEDS_REMAINING |
| Unmatched invoice line items | NEEDS_REVIEW | LINE_UNMATCHED |
| All checks pass | APPROVED | ALL_CHECKS_PASSED |

"High severity" threshold for AMOUNT_VARIANCE_HIGH: default a variance above 5% of expected (configurable).

Expected total is **recomputed** from PO price, invoiced quantity and tax, never taken from the invoice's own total.

---

## 6. Architecture

### 6.1 Layers

| Layer | Responsibility | Deterministic |
| --- | --- | --- |
| 1. Ingestion | Validate file, store original, compute SHA-256, create invoice record, enqueue job | Yes |
| 2. Document processing | Detect PDF type per page (text / scanned / mixed). Native text first (PyMuPDF), OCR fallback (Tesseract). Return text plus word-level confidence and bounding boxes | Yes (pin engine versions) |
| 3. Extraction | Map text to the canonical schema using rules and optionally an LLM. Attach confidence, page, bbox and method to each field. Run source verification | No (output is persisted) |
| 4. Normalisation | Dates, numbers, currency codes, units, vendor names, invoice-number keys, missing vs zero | Yes |
| 5. Evidence gathering | Vendor lookup, PO candidate search and scoring, duplicate search, balance lookup. Produces facts, not verdicts | Yes |
| 6. Decision engine | Pure function: canonical invoice + evidence + policy to findings and decision | Yes |
| 7. Presentation and review | API, dashboard, reviewer actions, audit viewer | n/a |

### 6.2 Pipeline states

`received -> typed -> text_extracted -> fields_extracted -> normalised -> evidence_gathered -> decided -> (in_review -> resolved)`

Each stage reads inputs from the DB, writes outputs plus an audit event in one transaction, and is **idempotent** so a failed run resumes at the failed stage. Processing is asynchronous via a database-backed job table.

### 6.3 Stack

- Backend: Python 3.11+, FastAPI, SQLAlchemy plus Alembic migrations, Pydantic for the canonical schema.
- OCR and PDF: Tesseract via `pytesseract` (system binary, pin the version), PyMuPDF (native text and page rendering at about 300 DPI), OpenCV (deskew, denoise, binarise), optionally `ocrmypdf`.
- DB: PostgreSQL (SQLite with WAL acceptable for a demo).
- Queue: DB-backed job table; Celery or RQ later if scaling.
- Frontend: React dashboard or server-rendered pages.
- Tests: pytest. Policy: YAML loaded and versioned in the DB.

### 6.4 OCR guidance

1. Try native text extraction first. OCR only pages with little or no text layer.
2. Render at about 300 DPI, then deskew, denoise and binarise.
3. Run Tesseract through `image_to_data` to get word confidence and boxes. Store engine name and version in `field_evidence.method`.
4. Post-process: normalise rupee symbol variants (the symbol, Rs, INR) to a currency code. Use digit-only handling for amount fields and be alert to O/0 and l/1 confusion in invoice numbers.
5. Do not trust OCR confidence alone. Cross-check with arithmetic (line totals sum to subtotal) and GSTIN checksum. A field passing arithmetic is more trustworthy than one with only a high OCR score.
6. Tesseract confidences (0 to 100) are not calibrated probabilities. Calibrate the 0.90 and 0.75 thresholds on the labelled fixtures.
7. Keep the OCR step behind `OcrEngine`. If scanned fixtures show wrong-but-confident fields, add PaddleOCR and compare.

---

## 7. Canonical invoice schema (contract between layers 3 and 6)

Version this schema with JSON Schema. Illustrative example (not real data):

```json
{
  "schema_version": 1,
  "document_type": "invoice",
  "vendor": {
    "name": "ABC Supplies Pvt Ltd",
    "address": null,
    "tax_id": "27AAAAA0000A1Z5",
    "bank_account": null
  },
  "invoice_number": "INV-2026-1042",
  "invoice_date": "2026-11-15",
  "due_date": null,
  "po_number": "PO-50021",
  "currency": "INR",
  "payment_terms": null,
  "prices_tax_inclusive": false,
  "subtotal": 50000,
  "discount": null,
  "shipping": null,
  "tax": { "total": 9000, "breakdown": [{"type": "IGST", "rate": 18, "amount": 9000}] },
  "grand_total": 59000,
  "line_items": [
    {
      "description": "Office Chairs",
      "sku": null,
      "quantity": 10,
      "unit": "NOS",
      "unit_price": 5000,
      "discount": null,
      "tax_rate": 18,
      "tax_amount": 9000,
      "line_total": 59000
    }
  ],
  "field_evidence": {
    "invoice_number": {"confidence": 0.98, "page": 1, "bbox": [0,0,0,0], "method": "parser", "source_verified": true}
  }
}
```

Required fields: vendor name, invoice number, invoice date, currency, grand total. Preferred: PO number (may be inferred, always labelled as inferred). Optional: addresses, due date, payment terms, tax ID per policy. Null means "not stated"; 0 means "stated as zero".

---

## 8. Data model

### 8.1 Reference data

```sql
vendors(vendor_id PK, legal_name, tax_id, status,            -- approved | pending | blocked
        allowed_currencies, payment_terms, bank_account_hash)
vendor_aliases(alias_id PK, vendor_id FK, alias_normalised)

purchase_orders(po_number PK, vendor_id FK, po_date, status, -- open | closed | cancelled
                currency, tax_basis,                         -- inclusive | exclusive
                total_value)
po_lines(po_line_id PK, po_number FK, sku, description,
         ordered_qty, unit, unit_price, tax_rate)
```

### 8.2 Invoices and extraction

```sql
invoices(invoice_id PK, file_path, file_sha256, received_at,
         pdf_type,                                           -- text | scanned | mixed
         status, current_extraction_id FK)

extractions(extraction_id PK, invoice_id FK, version,        -- immutable, versioned
            source,                                          -- machine | human_correction
            canonical_json, created_at, created_by)

field_evidence(evidence_id PK, extraction_id FK, field_path,
               raw_value, normalised_value, confidence,
               page, bbox, method,                           -- parser | ocr | llm
               source_verified BOOL)

invoice_lines(line_id PK, extraction_id FK, line_no, sku, description,
              qty, unit, unit_price, tax_rate, tax_amount, line_total)
```

### 8.3 Matching, reservations and decisions

```sql
po_candidates(invoice_id FK, extraction_id FK, po_number FK,
              score, score_breakdown_json, rank, selected BOOL,
              selection_basis)                               -- exact | inferred | human

po_reservations(reservation_id PK, po_number FK, po_line_id FK NULL,
                invoice_id FK, amount, qty,
                state,                                       -- active | provisional | released | consumed
                created_at, expires_at, released_at, reason)

decision_runs(decision_run_id PK, invoice_id FK, extraction_id FK,
              policy_version, decision, explanation_text, created_at)

validation_results(result_id PK, invoice_id FK, decision_run_id FK,
                   rule_id, status,                          -- passed | failed | skipped
                   severity, reason_code, inputs_json, message)

review_actions(action_id PK, invoice_id FK, reviewer_id,
               action,                                       -- correct_field | select_po | approve | reject | request_info
               before_json, after_json, reason, created_at)

audit_events(event_id PK, invoice_id FK, ts, stage, actor,   -- system | user id
             input_ref, result, detail_json)

policy_versions(policy_version PK, content_yaml, created_at, created_by)
```

Remaining PO balance = PO value (and line quantities) minus active and provisional reservations.

### 8.4 Concurrency

Reservation is the only place balance changes. Within one DB transaction: lock the PO row (`SELECT ... FOR UPDATE` on PostgreSQL, exclusive transaction on SQLite), compute remaining value and quantity from the ledger, then insert a reservation if the decision requires one. Two simultaneous invoices on one PO serialise on this lock, so the second sees the reduced balance. A concurrency test is mandatory (see section 11).

---

## 9. Decision engine design

```python
decide(invoice: CanonicalInvoice,
       evidence: Evidence,      # vendor result, PO candidates, duplicate hits, balances
       policy: Policy) -> DecisionResult
```

- `DecisionResult` contains the decision, the findings list (rule id, status, severity, reason code, inputs, message) and the explanation.
- Each rule is a small function with a stable id (e.g. `VENDOR_APPROVED`, `PO_UNIQUE`, `TOTAL_WITHIN_TOLERANCE`) returning passed, failed or skipped with its inputs.
- Policy sets thresholds, per-rule severity and rule enablement. Combination is fixed: most severe outcome wins.
- The explanation is assembled from findings by **templates**, not by a language model. It must cover: final decision, selected PO, vendor match result, duplicate result, financial comparison, quantity comparison, tolerance calculation, passed and failed validations, and reasons for human intervention.
- Layer 3 cannot read PO or vendor tables. Layer 6 cannot read the PDF or OCR output.

### 9.1 Duplicate detection detail

- Compare vendor identity, normalised invoice number, invoice date, total, currency, PO reference and file hash.
- Exact: same vendor, same normalised invoice number, same amount. Likely: different file hash, same vendor, amount and date, similar number. Possible: some fields match with insufficient evidence (treat as NEEDS_REVIEW). Reuse: same vendor and number but different amount or date (NEEDS_REVIEW).
- Consider invoices that are approved **and** pending review.

### 9.2 PO matching detail

1. Exact PO number on the invoice found in PO table: select it (basis `exact`).
2. Otherwise gather the vendor's open POs.
3. Score candidates (weights in policy). Auto-select only when top score at least `min_score` and lead over the second at least `min_lead_over_second` (basis `inferred`, always labelled).
4. Otherwise NEEDS_REVIEW with ranked candidates and score breakdowns.
5. For split invoices compare against **remaining** balance and quantity, not the original PO total.
6. If lines cannot be mapped: SKU, then description similarity, then aggregate total comparison with a flag. Never silently drop unmatched lines.

### 9.3 Financial validation detail

- Subtotal equals the sum of (quantity x unit price). Grand total equals subtotal minus discount plus additional charges plus tax, honouring the invoice's tax structure and rounding.
- Determine whether prices are tax-inclusive or exclusive (invoice and PO may differ). Normalise to one comparison basis, recompute expected total, compute variance and variance percent, apply tolerances, and explain the discrepancy in the result.
- Variance = |invoice amount minus expected amount|. Variance percent = variance divided by expected amount, times 100.

---

## 10. API

| Method and path | Purpose |
| --- | --- |
| `POST /invoices` | Upload a PDF. Returns invoice_id and status. Rejects non-PDF, oversized or encrypted files with a clear error. |
| `GET /invoices` | List with filters (status, decision, vendor, date). |
| `GET /invoices/{id}` | Full result: extracted fields, lines, vendor result, PO candidates, financial analysis, duplicate analysis, validation summary, decision, explanation. |
| `GET /invoices/{id}/file` | Original PDF. |
| `GET /invoices/{id}/audit` | Chronological audit events. |
| `POST /invoices/{id}/corrections` | Field corrections with reason. Creates a new extraction version and re-runs the decision. |
| `POST /invoices/{id}/select-po` | Human PO selection with reason. |
| `POST /invoices/{id}/resolution` | Approve, reject or request information, with mandatory reason. Subject to role and amount authority. |
| `POST /invoices/{id}/reprocess` | Re-run from a chosen stage. |
| `POST /reference/vendors/import`, `POST /reference/purchase-orders/import` | Load CSV or Excel into reference tables. |
| `GET /policy`, `PUT /policy` | Read or publish a new policy version. |

Authorisation: roles `reviewer` and `approver`. An amount threshold (configurable) requires a second approver. A user cannot approve their own corrections.

Dashboard result page must show: invoice details, line items, PO matching (selected plus alternatives), vendor validation, financial analysis, duplicate analysis, validation summary (passed, failed, skipped), decision, explanation, audit trail, and a link to the original PDF.

---

## 11. Testing

Build one **labelled fixture set** (target 30 to 50 invoices) serving both the demo and the metrics. Each fixture has the PDF, expected canonical fields and expected decision with reason codes. Generate synthetic invoices (text-based and scanned, with degraded scans) plus matching vendor and PO data.

| Fixture | Exercises | Expected |
| --- | --- | --- |
| Clean text invoice, exact PO | Happy path | APPROVED |
| Scanned, partly unreadable invoice number, missing PO, unclear total, distorted vendor name (edge case 1) | OCR, confidence, no invention | NEEDS_REVIEW |
| PO of 1,00,000: invoice A 60,000, invoice B 40,000, then invoice C 10,000 (edge case 2) | Reservation ledger | APPROVED, APPROVED, NEEDS_REVIEW (PO_EXHAUSTED) |
| Same invoice rescanned/compressed; INV-1042 vs INV 1042 (edge case 3) | Normalised duplicate | REJECTED (exact) or NEEDS_REVIEW (likely) |
| PO subtotal 10,000, tax 1,800, expected 11,800; invoice tax-inclusive total 11,802 (edge case 4) | Tax basis, tolerance | APPROVED with explained variance of 2 |
| Missing invoice number | Completeness | NEEDS_REVIEW |
| Two similar open POs, none cited | Matching ambiguity | NEEDS_REVIEW |
| Amount well above PO | Tolerance | NEEDS_REVIEW (high severity) |
| Blocked vendor | Vendor policy | REJECTED |
| Cancelled PO | PO status | REJECTED |
| Bundled line items | Aggregate matching | APPROVED or NEEDS_REVIEW with note |
| Changed bank details | Fraud control | NEEDS_REVIEW |
| Credit note | Document type | NEEDS_REVIEW |
| Invalid GSTIN | GST validation | NEEDS_REVIEW |
| Corrupt or encrypted PDF | Input validation | Clear failure, original preserved |
| Two concurrent invoices on one PO | Locking | Only one reserves the balance |

Unit-test the decision engine exhaustively (every reason code, every tolerance boundary), since it is pure.

Metrics to report: false approval rate (first priority, target zero on fixtures), critical-field extraction accuracy, PO match accuracy, duplicate precision and recall, financial calculation accuracy, auto-approval rate, review rate, average processing time.

---

## 12. Task backlog by milestone

Assumes about five weeks with one to two developers. Adjust when the deadline is confirmed.

### M0. Foundations (3 to 4 days)

- T0.1 Repo scaffold: `app/` (api, pipeline, extraction, decision, evidence, ocr, db), `tests/`, `fixtures/`, `docs/`, `policy/policy.yaml`, `README.md`, `docs/ASSUMPTIONS.md`.
- T0.2 Canonical schema as Pydantic models plus exported JSON Schema, with version field.
- T0.3 DB schema and Alembic migrations (section 8).
- T0.4 Policy loader and validator (section 4); versioned storage.
- T0.5 Synthetic reference data: vendors (with aliases and a blocked and a pending vendor), POs (open, closed, cancelled), PO lines. CSV importers.
- T0.6 Fixture plan: list of fixtures with expected decisions (section 11).
- **Exit:** schema, policy and sample data load; schemas reviewed by owner.

### M1. Ingestion and extraction (about 1 week)

- T1.1 `POST /invoices`: file validation (type, size, encryption), store original, SHA-256, create record, enqueue job.
- T1.2 PDF type detection per page.
- T1.3 Native text extraction (PyMuPDF) with word positions.
- T1.4 `OcrEngine` interface plus Tesseract implementation, preprocessing pipeline, word-level confidence and boxes.
- T1.5 Extraction to canonical schema (rules, optional LLM) with per-field evidence and source verification.
- T1.6 Normalisation (dates, numbers, currency codes, units, names, invoice-number key, missing vs zero).
- T1.7 Field-level validation and GSTIN format and checksum validation.
- T1.8 Audit events for every stage; idempotent resumable stages.
- **Exit:** clean and scanned fixtures produce canonical JSON with confidences; values not found in the source are rejected as missing.

### M2. Evidence and decision engine (about 1 week)

- T2.1 Vendor lookup with alias resolution, status and tax ID and bank details checks.
- T2.2 PO candidate search and scoring with logged breakdowns.
- T2.3 Duplicate search (exact, likely, reuse, possible).
- T2.4 Reservation ledger with row locking and provisional reservations with expiry.
- T2.5 Pure `decide()` with all rules in sections 5 and 9, templated explanations.
- T2.6 Unit tests for every reason code and tolerance boundary.
- **Exit:** four edge-case fixtures yield expected decisions; concurrency test passes.

### M3. Review workflow (about 1 week)

- T3.1 Reviewer screen: PDF beside fields, low-confidence highlighting, PO candidates, line-item and amount comparison tables, failed rules.
- T3.2 Corrections endpoint creating new extraction versions and re-running the pipeline.
- T3.3 PO selection and resolution endpoints with mandatory reasons, role and amount-authority checks, no self-approval.
- T3.4 All human actions written to `review_actions` and `audit_events`.
- **Exit:** a reviewer can resolve edge cases 1 and 3 end to end; every action is audited.

### M4. Dashboard, hardening and metrics (3 to 5 days)

- T4.1 Result page with all required sections (section 10) and audit viewer.
- T4.2 Error handling: preserve input on failure, clear processing errors, retry from failed stage.
- T4.3 Security basics: authentication and roles, upload validation, encryption at rest where feasible, no invoice content in logs, retention note.
- T4.4 Metrics report over the full fixture set.
- T4.5 Demo script covering the happy path and all four edge cases.
- **Exit:** full fixture run passes; false approval rate reported; demo rehearsed.

### M5. Optional extensions (only after M4 is stable)

Batch upload, email ingestion, notifications, PaddleOCR comparison, three-way matching design.

**Critical path:** canonical schema (M0) to extraction (M1) to decision engine (M2). Reviewer UI (M3) can start against mocked decision results once the decision output format is fixed at the end of M0.

---

## 13. Non-functional requirements

Accuracy of critical fields and arithmetic; explainability of every decision; reliability (failures never lose invoices or results); handles hundreds of invoices; reasonable speed on multi-page PDFs; security (access control, upload validation, encryption, no content in logs, retention policy); auditability of every system action and human override; configurable rules and thresholds; consistency (same canonical invoice, evidence and policy version always give the same decision).

---

## 14. Open items for the project owner

1. Confirm the deadline so milestone dates can be fixed.
2. Confirm provisional reservations for pending-review invoices (assumed yes, 14-day expiry).
3. Confirm the amount threshold above which a second approver is required.
4. Decide whether OCR must stay fully local (current assumption: yes) or a cloud OCR may be considered later.
