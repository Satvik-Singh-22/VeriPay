# Assumptions

Agents: add an entry here whenever you choose the conservative behaviour due to ambiguity.

| # | Date | Task | Assumption | Reason |
|---|------|------|------------|--------|
| 1 | 2026-11-28 | T0.1 | SQLite (WAL) used as a demo/dev fallback; PostgreSQL is the production target | Spec s3 says PostgreSQL preferred, SQLite acceptable for demo |
| 2 | 2026-11-28 | T0.5 | Reference CSVs use a pipe character as the `allowed_currencies` separator; `alias_normalised` values are supplied already normalised | Normalisation is T1.6; importing pre-normalised aliases avoids duplicating that logic |
| 3 | 2026-11-28 | T0.5 | A duplicate key within one source file is reported and skipped; re-importing an existing row updates it | Prevents silent last-write-wins while keeping repeat loads idempotent |
| 4 | 2026-11-28 | T0.5 | Excel workbooks use the fixed sheet names `vendors`, `vendor_aliases`, `purchase_orders`, `po_lines` | Gives CSV and Excel the same dataset contract |
| 5 | 2026-11-28 | T0.6 | Where Spec s11 permits alternatives, stubs list every permitted decision and reason code | Avoids over-constraining fixtures the spec leaves open (duplicate, bundled lines, concurrency) |
| 6 | 2026-11-28 | T0.2 review | `CanonicalInvoice` lives in neutral `app/contracts`; policy field paths use `vendor.name` and `line_items[].quantity` | Keeps `app.decision` independent of `app.extraction` and gives confidence/required-field lookups one unambiguous convention |
| 7 | 2026-11-28 | T0.4 review | Invoice status `in_review` is used in policy `consider_states`; Spec s4's `pending_review` is treated as the same state | Spec s6.2 and the DB pipeline use `in_review`; a DB CHECK constraint now enforces the shared status list |
| 8 | 2026-11-29 | T0.2 review | `field_evidence` keys use concrete list indices (`line_items[0].quantity`); policy `critical_fields`/`required_fields` use the `[]` wildcard (`line_items[].quantity`) | Evidence is stored per extracted field, while a policy rule applies to every line item |
| 9 | 2026-11-29 | T0.4 review | Default `approval.second_approver_threshold` is 100000 INR | Spec requires a configurable amount threshold but gives no default; owner should confirm the currency and value |
| 10 | 2026-11-29 | T0.4 review | Default `intake.max_file_mb` is 10 MB | Spec requires an intake limit but gives no default; a small limit is the conservative choice |
| 11 | 2026-11-29 | T0.4 review | An expired provisional reservation is released (`reservations.on_expiry: release`) | Spec s3 requires an expiry; releasing never auto-approves and frees the PO balance for re-evaluation |
| 12 | 2026-11-29 | T0.3 | M1 adds `pipeline_jobs` and `document_pages` tables plus audit-event sequencing | Needed by the DB-backed stage queue in T1.2 and per-page evidence in T1.3/T1.4 |
| 13 | 2026-11-30 | T1.4 | OCR confidence is stored as a normalised 0..1 value; Tesseract emits 0..100 which is calibrated against the clean/degraded scan fixtures rather than treated as a probability | Spec s6.4 point 6; policy bands (0.90 accept / 0.75 review) are applied after calibration |
| 14 | 2026-11-30 | T1.6 | Ambiguous numeric dates on Indian invoices are read day-first, with a two-digit-year pivot (70+) | Spec ambiguity handling; conservative because month/day swap could move a date by a month |
| 15 | 2026-11-30 | T1.6 | OCR-only amounts are treated as unverified when they cannot be matched back to source text | Hard rule 5: no critical value may be trusted without source verification, including OCR output |
| 16 | 2026-11-30 | T1.7 | GSTIN checksum validation is enforced from policy (`validation.gstin_checksum_required`); the fixture GSTINs were corrected to be checksum-valid while keeping an intentionally invalid one | Spec hard rule 7 requires conservative handling of invalid tax identifiers |
| 17 | 2026-12-01 | M2 gate | `PO_EXHAUSTED` is emitted when the remaining PO balance is zero or negative; a positive but insufficient balance is `AMOUNT_EXCEEDS_REMAINING` | Matches Spec s5 wording and fixtures 3/16; the two codes answer different questions ("nothing left" vs "not enough left") |
| 18 | 2026-12-01 | M2 gate | A small over-balance is measured with the same absolute AND percentage auto-approve tolerances as invoice-vs-expected, so a rounding difference cannot contradict the variance rule | Avoids a false NEEDS_REVIEW on fixture 4 (11,802 vs 11,800); conservative because both limits must be satisfied |
| 19 | 2026-12-01 | M2 gate | A shared invoice date alone is not duplicate evidence; a candidate needs the same amount (or a stronger signal) to be classified `possible` | Two invoices from one vendor on one day are normal; flagging them produced false NEEDS_REVIEW in the split-PO fixture |
| 20 | 2026-12-01 | M2 gate | Line arithmetic accepts either the net (qty x price - discount) or the tax-inclusive line total, matching T1.7 validation | Extraction records tax-inclusive line totals on GST invoices; the engine must not reject what validation accepts |
| 21 | 2026-12-01 | M2 gate | Re-running the decision releases the invoice's earlier active/provisional reservations before reserving again; reservation quantity is the sum of invoice line quantities | Prevents stacked reservations when a correction re-runs the pipeline (hard rule 8); qty tracking previously always reserved 0 |
| 22 | 2026-12-01 | T3.1 | Only review routes require authentication; upload and audit endpoints stay open until T4.3 | Spec asks for auth on review endpoints now; hardening the rest is T4.3's scope |
| 23 | 2026-12-01 | T3.1 | `DecisionRun.evidence_json` stores the evidence snapshot so review shows vendor, duplicate and balance facts without re-gathering | No table otherwise persists duplicate hits or the vendor result |
| 24 | 2026-12-01 | T3.2 | Human corrections are authoritative: confidence 1.0, method `human_correction`, `source_verified=True` | Hard rule 5 governs extraction; a human edit is the source of truth and is still re-checked by the engine |
| 25 | 2026-12-01 | T3.2 | Corrections are rejected on invoices whose status is `approved` or `rejected` | Prevents editing a resolved invoice; resolved invoices are still correctable |
| 26 | 2026-12-01 | T3.3 | A user who made a correction or a PO selection may not approve the same invoice | Spec names corrections; extending to PO selection is the conservative reading |
| 27 | 2026-12-01 | T3.3 | The auth token store is configuration-based (`AUTH_TOKENS`) with demo tokens until T4.3 | No user table exists; T4.3 replaces this with a real store |
| 28 | 2026-12-01 | T3.3 | Overrides of a rejected decision are allowed for an approver with `override=true` and are audited | Spec requires an explicit, audited approver override |
| 29 | 2026-12-01 | T3.4 | The reviewer screen uses an HttpOnly session cookie holding the demo token; T4.3 hardens signing and expiry | Keeps the UI usable without a separate auth backend |
