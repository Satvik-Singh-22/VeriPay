# M0 Owner Review — Canonical Schema and Policy

**Status:** approved 2026-11-29
**Prepared:** 2026-11-29
**Reviewer:** owner

This was the only open item in the M0 exit gate. All code, migrations, reference data, fixture
stubs and automated checks are complete.

## What to review

| Area | File |
| --- | --- |
| Canonical invoice contract | `app/contracts/invoice.py` |
| Exported JSON Schema | `app/contracts/invoice.schema.json` |
| Policy model and validation | `app/policy/schema.py` |
| Active policy values | `policy/policy.yaml` |
| Assumptions made where the spec was ambiguous | `docs/ASSUMPTIONS.md` |
| M0 task status | `docs/MILESTONES.md` |

## Canonical invoice schema

The contract is a neutral Pydantic model shared by extraction and decision. It does not import
any application layer.

Key decisions:

- Money and quantities use `Decimal`, never binary floating point.
- Null means “not stated”; `0` means a stated zero. This applies to tax, discount, shipping,
  quantities and line totals.
- `document_type` is a closed `Literal`:
  `invoice | credit_note | debit_note | advance | unknown`.
- `extraction_source` is a closed `Literal`: `machine | human_correction`.
- Unknown keys are rejected at every level (`extra="forbid"`), so an LLM or parser cannot silently
  smuggle extra fields into the canonical record.
- `invoice_date` and `due_date` are `datetime.date` values and serialise as ISO 8601.
- `bbox` is either empty or exactly four numbers.
- A normal invoice rejects negative `quantity` and `unit_price`; credit notes may carry negative
  totals.
- `field_evidence` keys use concrete list indices (`line_items[0].quantity`). Policy paths use the
  `[]` wildcard (`line_items[].quantity`).

## Policy

`policy/policy.yaml` is version `2`. The loader validates it, caches it per resolved path, and
publishes versions to `policy_versions`.

### Confidence

| Setting | Value |
| --- | --- |
| `accept_at_or_above` | `0.90` |
| `review_band_low` | `0.75` |
| `critical_fields` | `vendor.name`, `invoice_number`, `invoice_date`, `currency`, `grand_total`, `po_number`, `line_items[].quantity`, `line_items[].line_total` |
| `required_fields` | `vendor.name`, `invoice_number`, `invoice_date`, `currency`, `grand_total` |
| `supported_document_types` | `[invoice]` |

### Tolerances

| Setting | Value |
| --- | --- |
| Invoice total absolute / percentage | `50` / `0.5%` |
| Invoice total high-severity percentage | `5%` |
| Unit price absolute / percentage | `1` / `0.5%` |
| Line arithmetic absolute | `1` |
| Invoice arithmetic absolute | `5` |
| Quantity over remaining | `0%` |
| Cumulative over PO value | `0` |

### PO matching

- `min_score`: `0.80`
- `min_lead_over_second`: `0.15`
- Weights: SKU `0.30`, description `0.20`, quantity `0.15`, unit price `0.15`, date proximity
  `0.05`, total amount `0.15` (sum `1.00`)

### Duplicates, reservations and authority

- Duplicate normalisation: uppercase, strip non-alphanumeric, strip leading zeros in the numeric
  part.
- Duplicate states considered: `approved`, `in_review`.
- Provisional reservation for review invoices: enabled.
- Reservation expiry: `14` days, then `release`.
- Second-approver threshold: `100000`.
- Maximum upload size: `10` MB.
- Rule severities: `VENDOR_BLOCKED`, `PO_CANCELLED` and `DUPLICATE_CONFIRMED` are `reject`; all
  other rules default to `review`.

## Owner decisions (approved)

These are recorded in `docs/ASSUMPTIONS.md` and are the points most worth an explicit yes/no:

- [x] `approval.second_approver_threshold = 100000` (currency and amount)
- [x] `intake.max_file_mb = 10`
- [x] `reservations.provisional_expiry_days = 14` and `on_expiry = release`
- [x] `duplicates.consider_states` uses `in_review` (the DB/pipeline name) rather than the spec
      s4 example `pending_review`
- [x] The tolerances, PO matching weights and confidence bands are acceptable defaults

## Verification evidence

```text
pytest -q
119 passed

ruff check .
All checks passed!

mypy app
Success: no issues found in 23 source files

lint-imports
Decision layer independence KEPT
Extraction layer independence KEPT
Contracts layer neutrality KEPT
Contracts: 3 kept, 0 broken.
```

Migrations were also verified on SQLite and PostgreSQL 16. The PostgreSQL check included
`alembic upgrade head`, loading 26 reference rows, an idempotent second load reporting
`unchanged=26`, rejection of an invalid invoice status, and `alembic downgrade base`.

## Sign-off

- [x] Canonical schema approved
- [x] Policy values approved
- [x] Assumptions 1–11 reviewed

Owner: repository owner  Date: 2026-11-29

Notes:

Approved via project chat. M0 exit gate passed; M1 is unblocked.
