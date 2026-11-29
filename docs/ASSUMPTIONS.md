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
