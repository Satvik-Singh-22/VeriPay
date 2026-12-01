# Fixture Plan — completed in M4

Status: all 16 Spec s11 scenarios are implemented with generated PDFs and canonical expectations in
`fixtures/expected/*.json`; 16 additional labelled variations live in `fixtures/corpus/*.json`.
`python -m scripts.export_fixtures --output var/demo` materialises the PDFs and
`python -m scripts.run_fixtures` reports the metrics.

Reference data for these fixtures lives in `fixtures/reference/`:

- `vendors.csv` — approved, pending and blocked vendors, tax IDs and aliases
- `vendor_aliases.csv` — normalised aliases for the vendors
- `purchase_orders.csv` — open, closed and cancelled POs; inclusive and exclusive tax bases
- `po_lines.csv` — lines for the split (`PO-100000`), tolerance (`PO-11800`) and ambiguous POs

| # | Fixture ID | Spec s11 scenario | Documents | Expected decision(s) | Reason code(s) |
|---|------------|-------------------|-----------|----------------------|----------------|
| 1 | `clean_text_exact_po` | Clean text invoice, exact PO | `clean_text_exact_po.pdf` | APPROVED | ALL_CHECKS_PASSED |
| 2 | `scanned_partly_unreadable` | Scanned, partly unreadable invoice number, missing PO, unclear total, distorted vendor name (edge case 1) | `scanned_partly_unreadable.pdf` | NEEDS_REVIEW | FIELD_MISSING, FIELD_LOW_CONFIDENCE, PO_NOT_FOUND |
| 3 | `split_po_100000` | PO of 1,00,000: invoice A 60,000, invoice B 40,000, then invoice C 10,000 (edge case 2) | `split_po_100000_invoice_a.pdf`, `..._b.pdf`, `..._c.pdf` | A: APPROVED, B: APPROVED, C: NEEDS_REVIEW | A/B: ALL_CHECKS_PASSED; C: PO_EXHAUSTED |
| 4 | `duplicate_rescan` | Same invoice rescanned/compressed; INV-1042 vs INV 1042 (edge case 3) | `duplicate_rescan_original.pdf`, `duplicate_rescan.pdf` | Original: APPROVED; rescan: REJECTED (exact) or NEEDS_REVIEW (likely) | ALL_CHECKS_PASSED; DUPLICATE_CONFIRMED or DUPLICATE_LIKELY |
| 5 | `tax_inclusive_variance` | PO subtotal 10,000, tax 1,800, expected 11,800; invoice tax-inclusive total 11,802 (edge case 4) | `tax_inclusive_variance.pdf` | APPROVED (variance 2) | ALL_CHECKS_PASSED |
| 6 | `missing_invoice_number` | Missing invoice number | `missing_invoice_number.pdf` | NEEDS_REVIEW | FIELD_MISSING |
| 7 | `ambiguous_po` | Two similar open POs, none cited | `ambiguous_po.pdf` | NEEDS_REVIEW | PO_AMBIGUOUS |
| 8 | `amount_above_po` | Amount well above PO | `amount_above_po.pdf` | NEEDS_REVIEW | AMOUNT_VARIANCE_HIGH |
| 9 | `blocked_vendor` | Blocked vendor | `blocked_vendor.pdf` | REJECTED | VENDOR_BLOCKED |
| 10 | `cancelled_po` | Cancelled PO | `cancelled_po.pdf` | REJECTED | PO_CANCELLED |
| 11 | `bundled_line_items` | Bundled line items | `bundled_line_items.pdf` | APPROVED or NEEDS_REVIEW with note | ALL_CHECKS_PASSED or LINE_UNMATCHED |
| 12 | `changed_bank_details` | Changed bank details | `changed_bank_details.pdf` | NEEDS_REVIEW | BANK_DETAILS_CHANGED |
| 13 | `credit_note` | Credit note | `credit_note.pdf` | NEEDS_REVIEW | DOC_TYPE_UNSUPPORTED |
| 14 | `invalid_gstin` | Invalid GSTIN | `invalid_gstin.pdf` | NEEDS_REVIEW | TAX_INVALID |
| 15 | `corrupt_or_encrypted_pdf` | Corrupt or encrypted PDF | `corrupt_or_encrypted.pdf` | REJECTED | INPUT_UNREADABLE_FILE |
| 16 | `concurrent_invoices` | Two concurrent invoices on one PO | `concurrent_invoice_a.pdf`, `concurrent_invoice_b.pdf` | One APPROVED; the other NEEDS_REVIEW | ALL_CHECKS_PASSED; PO_EXHAUSTED |

Notes:

- Row 3 must be processed in order so the reservation ledger sees 60,000 then 40,000 against
  the 1,00,000 PO.
- Row 16 asserts that exactly one reservation is created; which invoice wins depends on
  serialisation order.
- Row 5 is the only fixture where a non-zero variance is acceptable, and the explanation must
  state the variance of 2.
