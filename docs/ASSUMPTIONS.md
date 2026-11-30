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
