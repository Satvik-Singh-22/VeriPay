"""Pure deterministic decision engine (T2.5)."""

from __future__ import annotations

from decimal import Decimal
from difflib import SequenceMatcher
from typing import Any

from app.contracts.evidence import Evidence
from app.contracts.invoice import CanonicalInvoice
from app.decision.explanation import generate_explanation
from app.decision.result import DecisionResult, Finding
from app.policy.schema import Policy
from app.tax.gstin import validate_gstin


def _severity(policy: Policy, reason_code: str) -> str:
    sev = getattr(policy.rules, reason_code, None)
    if sev is None and policy.rules.model_extra:
        sev = policy.rules.model_extra.get(reason_code)
    if sev is not None:
        return str(sev)
    # defaults: reject for known hard rejects, else review
    if reason_code in {"VENDOR_BLOCKED", "PO_CANCELLED", "DUPLICATE_CONFIRMED"}:
        return "reject"
    return "review"


def _finding(
    rule_id: str,
    status: str,
    reason_code: str | None = None,
    severity: str | None = None,
    inputs: dict[str, Any] | None = None,
    message: str = "",
) -> Finding:
    return Finding(
        rule_id=rule_id,
        status=status,
        severity=severity,
        reason_code=reason_code,
        inputs=inputs or {},
        message=message,
    )


def _map_invoice_lines(
    invoice: CanonicalInvoice, po_lines: list[dict[str, Any]]
) -> list[dict[str, Any] | None]:
    """Map each invoice line to at most one PO line.

    Matching order is SKU, then description similarity, then positional mapping
    only when both sides have the same number of lines. A line that cannot be
    mapped stays ``None`` so callers can flag it instead of silently dropping it.
    """
    mapping: list[dict[str, Any] | None] = []
    invoice_lines = invoice.line_items or []
    for index, li in enumerate(invoice_lines):
        best: dict[str, Any] | None = None
        if li.sku:
            for pl in po_lines:
                if pl.get("sku") and str(pl["sku"]).strip().lower() == str(li.sku).strip().lower():
                    best = pl
                    break
        if best is None and li.description:
            best_score = 0.0
            for pl in po_lines:
                desc = pl.get("description") or ""
                sim = SequenceMatcher(None, (li.description or "").lower(), desc.lower()).ratio()
                if sim > best_score and sim >= 0.5:
                    best_score = sim
                    best = pl
        if best is None and po_lines and len(invoice_lines) == len(po_lines):
            if index < len(po_lines):
                best = po_lines[index]
        mapping.append(best)
    return mapping


def decide(invoice: CanonicalInvoice, evidence: Evidence, policy: Policy) -> DecisionResult:
    findings: list[Finding] = []

    # DOC_TYPE
    if invoice.document_type != "invoice":
        findings.append(
            _finding(
                "DOC_TYPE_STANDARD",
                "failed",
                "DOC_TYPE_UNSUPPORTED",
                _severity(policy, "DOC_TYPE_UNSUPPORTED"),
                {},
                "Document is not a standard invoice",
            )
        )
    else:
        findings.append(_finding("DOC_TYPE_STANDARD", "passed", None, None, {}, "Standard invoice"))

    # FIELD_MISSING (mandatory)
    missing = []
    if not invoice.vendor or not invoice.vendor.name:
        missing.append("vendor.name")
    if not invoice.invoice_number:
        missing.append("invoice_number")
    if invoice.invoice_date is None:
        missing.append("invoice_date")
    if not invoice.currency:
        missing.append("currency")
    if invoice.grand_total is None:
        missing.append("grand_total")
    if missing:
        findings.append(
            _finding(
                "MANDATORY_FIELDS",
                "failed",
                "FIELD_MISSING",
                _severity(policy, "FIELD_MISSING"),
                {"missing": missing},
                f"Missing: {', '.join(missing)}",
            )
        )
    else:
        findings.append(
            _finding("MANDATORY_FIELDS", "passed", None, None, {}, "Mandatory fields present")
        )

    # FIELD_LOW_CONFIDENCE / source verification
    low = []
    fe = invoice.field_evidence or {}
    critical = list(policy.confidence.critical_fields)
    # map critical field paths to evidence keys
    for cf in critical:
        if cf == "po_number" and not invoice.po_number:
            continue
        if cf.startswith("line_items."):
            continue
        ev = fe.get(cf)
        if ev is None:
            continue
        if not ev.source_verified:
            low.append(cf)
            continue
        if ev.confidence < policy.confidence.review_band_low:
            low.append(cf)
            continue
        if ev.confidence < policy.confidence.accept_at_or_above:
            # review band: accepted but flagged -> forces review
            low.append(cf)
    # line items critical
    for idx, li in enumerate(invoice.line_items or []):
        for f in ("quantity", "line_total"):
            # only if present
            val = getattr(li, f if f != "line_total" else "line_total", None)
            if f == "quantity":
                val = li.quantity
            else:
                val = li.line_total
            if val is None:
                continue
            ev = fe.get(f"line_items[{idx}].{f}") or fe.get(f"line_items.{f}")
            if ev is not None:
                if not ev.source_verified or ev.confidence < policy.confidence.review_band_low:
                    low.append(f"line_items[{idx}].{f}")
    if low:
        findings.append(
            _finding(
                "FIELD_CONFIDENCE",
                "failed",
                "FIELD_LOW_CONFIDENCE",
                _severity(policy, "FIELD_LOW_CONFIDENCE"),
                {"fields": low},
                "Low confidence/unverified fields",
            )
        )
    else:
        findings.append(
            _finding("FIELD_CONFIDENCE", "passed", None, None, {}, "Field confidence OK")
        )

    # VENDOR
    vev = evidence.vendor
    if vev.is_unknown:
        findings.append(
            _finding(
                "VENDOR_KNOWN",
                "failed",
                "VENDOR_UNKNOWN",
                _severity(policy, "VENDOR_UNKNOWN"),
                {},
                "Vendor not in master",
            )
        )
    else:
        findings.append(_finding("VENDOR_KNOWN", "passed", None, None, {}, "Vendor known"))
        status = vev.status
        if status == "pending":
            findings.append(
                _finding(
                    "VENDOR_STATUS",
                    "failed",
                    "VENDOR_PENDING",
                    _severity(policy, "VENDOR_PENDING"),
                    {"status": status},
                    "Vendor pending",
                )
            )
        elif status == "blocked":
            findings.append(
                _finding(
                    "VENDOR_STATUS",
                    "failed",
                    "VENDOR_BLOCKED",
                    _severity(policy, "VENDOR_BLOCKED"),
                    {"status": status},
                    "Vendor blocked",
                )
            )
        else:
            findings.append(
                _finding(
                    "VENDOR_STATUS", "passed", None, None, {"status": status}, "Vendor approved"
                )
            )
        if vev.tax_id_match is False:
            findings.append(
                _finding(
                    "VENDOR_TAXID",
                    "failed",
                    "VENDOR_TAXID_MISMATCH",
                    _severity(policy, "VENDOR_TAXID_MISMATCH"),
                    {},
                    "Tax ID mismatch",
                )
            )
        else:
            findings.append(_finding("VENDOR_TAXID", "passed", None, None, {}, "Tax ID OK"))
        if vev.bank_details_changed:
            findings.append(
                _finding(
                    "VENDOR_BANK",
                    "failed",
                    "BANK_DETAILS_CHANGED",
                    _severity(policy, "BANK_DETAILS_CHANGED"),
                    {},
                    "Bank details changed",
                )
            )
        else:
            findings.append(_finding("VENDOR_BANK", "passed", None, None, {}, "Bank details OK"))

    # VENDOR_PO_MISMATCH
    pev = evidence.po
    if evidence.vendor.matched_vendor_id and pev.selected_po:
        # vendor-po mismatch handled separately
        pass
    # We'll handle mismatch if evidence.vendor has vendor_po_mismatch flag
    if pev.vendor_mismatch:
        findings.append(
            _finding(
                "VENDOR_PO_MATCH",
                "failed",
                "VENDOR_PO_MISMATCH",
                _severity(policy, "VENDOR_PO_MISMATCH"),
                {},
                "Vendor differs from PO vendor",
            )
        )
    else:
        findings.append(
            _finding("VENDOR_PO_MATCH", "passed", None, None, {}, "Vendor/PO vendor OK")
        )

    # PO matching
    if pev.exact_match:
        findings.append(
            _finding("PO_FOUND", "passed", None, None, {"po": pev.selected_po}, "Exact PO match")
        )
    elif pev.selected_po:
        findings.append(
            _finding("PO_FOUND", "passed", None, None, {"po": pev.selected_po}, "PO inferred")
        )
    elif pev.candidates:
        if pev.ambiguous:
            findings.append(
                _finding(
                    "PO_UNIQUE",
                    "failed",
                    "PO_AMBIGUOUS",
                    _severity(policy, "PO_AMBIGUOUS"),
                    {},
                    "Multiple plausible POs",
                )
            )
        else:
            # candidates exist but no selection -> maybe low score
            findings.append(
                _finding(
                    "PO_FOUND",
                    "failed",
                    "PO_NOT_FOUND",
                    _severity(policy, "PO_NOT_FOUND"),
                    {},
                    "No PO selected",
                )
            )
    else:
        if invoice.po_number:
            findings.append(
                _finding(
                    "PO_FOUND",
                    "failed",
                    "PO_NOT_FOUND",
                    _severity(policy, "PO_NOT_FOUND"),
                    {},
                    "PO not found",
                )
            )
        else:
            findings.append(
                _finding(
                    "PO_FOUND",
                    "failed",
                    "PO_NOT_FOUND",
                    _severity(policy, "PO_NOT_FOUND"),
                    {},
                    "No PO reference",
                )
            )

    if pev.multiple_referenced:
        findings.append(
            _finding(
                "PO_SINGLE",
                "failed",
                "PO_MULTIPLE_REFERENCED",
                _severity(policy, "PO_MULTIPLE_REFERENCED"),
                {},
                "Multiple POs referenced",
            )
        )
    else:
        findings.append(_finding("PO_SINGLE", "passed", None, None, {}, "Single PO"))

    # PO status
    if pev.selected_po:
        st = pev.po_status
        if st == "cancelled":
            findings.append(
                _finding(
                    "PO_STATUS",
                    "failed",
                    "PO_CANCELLED",
                    _severity(policy, "PO_CANCELLED"),
                    {"status": st},
                    "PO cancelled",
                )
            )
        elif st == "closed":
            findings.append(
                _finding(
                    "PO_STATUS",
                    "failed",
                    "PO_NOT_OPEN",
                    _severity(policy, "PO_NOT_OPEN"),
                    {"status": st},
                    "PO closed",
                )
            )
        elif st != "open":
            findings.append(
                _finding(
                    "PO_STATUS",
                    "failed",
                    "PO_NOT_OPEN",
                    _severity(policy, "PO_NOT_OPEN"),
                    {"status": st},
                    "PO not open",
                )
            )
        else:
            findings.append(_finding("PO_STATUS", "passed", None, None, {"status": st}, "PO open"))
    else:
        findings.append(_finding("PO_STATUS", "skipped", None, None, {}, "No PO selected"))

    # Currency mismatch
    if (
        pev.selected_po
        and invoice.currency
        and pev.po_currency
        and invoice.currency != pev.po_currency
    ):
        findings.append(
            _finding(
                "CURRENCY_MATCH",
                "failed",
                "CURRENCY_MISMATCH",
                _severity(policy, "CURRENCY_MISMATCH"),
                {"invoice": invoice.currency, "po": pev.po_currency},
                "Currency mismatch",
            )
        )
    else:
        findings.append(_finding("CURRENCY_MATCH", "passed", None, None, {}, "Currency OK"))

    # PO exhausted / remaining
    if pev.selected_po:
        remaining = pev.remaining_amount
        over_balance = False
        if remaining is not None and invoice.grand_total is not None:
            excess = invoice.grand_total - remaining
            if excess > 0:
                # The same auto-approve tolerance that governs invoice-vs-expected
                # also governs a small over-balance, so a rounding difference
                # cannot contradict an otherwise passing variance check.
                tol_abs = policy.tolerances.invoice_total_vs_expected.auto_approve_abs
                tol_pct = policy.tolerances.invoice_total_vs_expected.auto_approve_pct
                within_abs = excess <= tol_abs
                within_pct = (
                    remaining > 0 and (excess / remaining * 100) <= tol_pct
                )
                over_balance = not (within_abs and within_pct)
        if over_balance:
            # A zero balance means the PO is fully invoiced; any positive but
            # insufficient balance is a plain over-balance variance.
            reason = "PO_EXHAUSTED" if remaining is not None and remaining <= 0 else (
                "AMOUNT_EXCEEDS_REMAINING"
            )
            findings.append(
                _finding(
                    "PO_BALANCE",
                    "failed",
                    reason,
                    _severity(policy, reason),
                    {"remaining": str(remaining)},
                    (
                        "PO fully invoiced"
                        if reason == "PO_EXHAUSTED"
                        else "Exceeds remaining balance"
                    ),
                )
            )
        else:
            findings.append(_finding("PO_BALANCE", "passed", None, None, {}, "Balance OK"))
        # qty remaining check
        if pev.remaining_qty is not None:
            inv_qty = sum(
                (li.quantity or Decimal(0) for li in (invoice.line_items or [])), Decimal(0)
            )
            if inv_qty > pev.remaining_qty and pev.remaining_qty >= 0:
                findings.append(
                    _finding(
                        "PO_QTY",
                        "failed",
                        "QTY_EXCEEDS_REMAINING",
                        _severity(policy, "QTY_EXCEEDS_REMAINING"),
                        {},
                        "Qty exceeds remaining",
                    )
                )
            else:
                findings.append(_finding("PO_QTY", "passed", None, None, {}, "Qty OK"))
    else:
        findings.append(_finding("PO_BALANCE", "skipped", None, None, {}, "No PO"))

    # DUPLICATES
    dup_hits = evidence.duplicates.hits
    if dup_hits:
        if any(h.classification == "exact" for h in dup_hits):
            findings.append(
                _finding(
                    "DUPLICATE_CHECK",
                    "failed",
                    "DUPLICATE_CONFIRMED",
                    _severity(policy, "DUPLICATE_CONFIRMED"),
                    {"hits": [h.invoice_id for h in dup_hits]},
                    "Exact duplicate",
                )
            )
        elif any(h.classification == "number_reuse" for h in dup_hits):
            findings.append(
                _finding(
                    "DUPLICATE_CHECK",
                    "failed",
                    "INVOICE_NUMBER_REUSED",
                    _severity(policy, "INVOICE_NUMBER_REUSED"),
                    {},
                    "Invoice number reused",
                )
            )
        elif any(h.classification == "likely" for h in dup_hits):
            findings.append(
                _finding(
                    "DUPLICATE_CHECK",
                    "failed",
                    "DUPLICATE_LIKELY",
                    _severity(policy, "DUPLICATE_LIKELY"),
                    {},
                    "Likely duplicate",
                )
            )
        else:
            findings.append(
                _finding(
                    "DUPLICATE_CHECK",
                    "failed",
                    "DUPLICATE_LIKELY",
                    _severity(policy, "DUPLICATE_LIKELY"),
                    {},
                    "Possible duplicate",
                )
            )
    else:
        findings.append(_finding("DUPLICATE_CHECK", "passed", None, None, {}, "No duplicates"))

    # TAX validation: GSTIN format/checksum and CGST+SGST vs IGST
    tax_issues = []
    gstin = invoice.vendor.tax_id
    if gstin:
        # basic length 15
        if len(gstin) != 15:
            tax_issues.append("GSTIN_LENGTH")
        else:
            ok, tax_reason = validate_gstin(
                gstin, checksum=policy.validation.gstin_checksum_required
            )
            if not ok and tax_reason:
                tax_issues.append(f"GSTIN_{tax_reason.upper()}")
    # CGST+SGST vs IGST consistency from tax breakdown
    if invoice.tax and invoice.tax.breakdown:
        cgst = sum(
            (b.amount for b in invoice.tax.breakdown if "CGST" in b.type.upper()), Decimal(0)
        )
        sgst = sum(
            (b.amount for b in invoice.tax.breakdown if "SGST" in b.type.upper()), Decimal(0)
        )
        igst = sum(
            (b.amount for b in invoice.tax.breakdown if "IGST" in b.type.upper()), Decimal(0)
        )
        if cgst > 0 or sgst > 0:
            if igst > 0:
                tax_issues.append("CGST_SGST_AND_IGST")
        # total check
        if invoice.tax.total is not None:
            calc = (
                cgst
                + sgst
                + igst
                + sum(
                    (
                        b.amount
                        for b in invoice.tax.breakdown
                        if "CGST" not in b.type.upper()
                        and "SGST" not in b.type.upper()
                        and "IGST" not in b.type.upper()
                    ),
                    Decimal(0),
                )
            )
            if abs(calc - invoice.tax.total) > Decimal("1"):
                tax_issues.append("TAX_TOTAL_MISMATCH")
    if tax_issues:
        findings.append(
            _finding(
                "TAX_VALIDATION",
                "failed",
                "TAX_INVALID",
                _severity(policy, "TAX_INVALID"),
                {"issues": tax_issues},
                "Tax invalid",
            )
        )
    else:
        findings.append(_finding("TAX_VALIDATION", "passed", None, None, {}, "Tax OK"))

    # INTERNAL ARITHMETIC
    # per line
    line_issues = []
    if invoice.line_items:
        for idx, li in enumerate(invoice.line_items):
            if li.quantity is not None and li.unit_price is not None and li.line_total is not None:
                net = li.quantity * li.unit_price - (li.discount or Decimal(0))
                candidates = [net]
                if li.tax_amount is not None:
                    candidates.append(net + li.tax_amount)
                line_total = li.line_total
                difference = min(abs(line_total - candidate) for candidate in candidates)
                if difference > policy.tolerances.line_arithmetic_abs:
                    expected = min(candidates, key=lambda c: abs(line_total - c))
                    line_issues.append(
                        {"line": idx, "expected": str(expected), "actual": str(li.line_total)}
                    )
        # subtotal
        calc_sub = sum(
            (
                (li.quantity or Decimal(0)) * (li.unit_price or Decimal(0))
                for li in invoice.line_items
            ),
            Decimal(0),
        )
        if (
            invoice.subtotal is not None
            and abs(calc_sub - invoice.subtotal) > policy.tolerances.invoice_arithmetic_abs
        ):
            line_issues.append(
                {"subtotal": True, "expected": str(calc_sub), "actual": str(invoice.subtotal)}
            )
    # grand total components (only when enough components are stated)
    if invoice.grand_total is not None and (
        invoice.subtotal is not None or invoice.tax is not None
    ):
        sub = invoice.subtotal or Decimal(0)
        disc = invoice.discount or Decimal(0)
        ship = invoice.shipping or Decimal(0)
        tax_total = (invoice.tax.total if invoice.tax else Decimal(0)) or Decimal(0)
        calc_total = sub - disc + ship + tax_total
        if abs(calc_total - invoice.grand_total) > policy.tolerances.invoice_arithmetic_abs:
            line_issues.append(
                {
                    "grand_total": True,
                    "expected": str(calc_total),
                    "actual": str(invoice.grand_total),
                }
            )
    if line_issues:
        findings.append(
            _finding(
                "ARITHMETIC",
                "failed",
                "ARITHMETIC_MISMATCH",
                _severity(policy, "ARITHMETIC_MISMATCH"),
                {"issues": line_issues},
                "Arithmetic mismatch",
            )
        )
    else:
        findings.append(_finding("ARITHMETIC", "passed", None, None, {}, "Arithmetic OK"))

    # FINANCIAL VARIANCE vs expected (PO price * qty + tax)
    line_mapping: list[dict[str, Any] | None] = []
    if pev.selected_po:
        po_lines = pev.po_lines or []
        line_mapping = _map_invoice_lines(invoice, po_lines)
        expected_sub = Decimal(0)
        mapped = False
        for li, best in zip(invoice.line_items or [], line_mapping, strict=False):
            if best is not None:
                qty = li.quantity if li.quantity is not None else Decimal(0)
                price = Decimal(str(best.get("unit_price", 0)))
                expected_sub += qty * price
                mapped = True
        if not mapped or not po_lines:
            expected_total = pev.po_total_value
        else:
            tax_rate = None
            if po_lines:
                rates = [pl.get("tax_rate") for pl in po_lines if pl.get("tax_rate") is not None]
                if rates:
                    tax_rate = Decimal(str(rates[0]))
            if pev.po_tax_basis == "exclusive":
                if tax_rate is None:
                    for li in invoice.line_items or []:
                        if li.tax_rate is not None:
                            tax_rate = li.tax_rate
                            break
                if tax_rate is not None:
                    expected_tax = expected_sub * (tax_rate / Decimal(100))
                else:
                    expected_tax = Decimal(0)
                expected_total = expected_sub + expected_tax
            else:
                expected_total = expected_sub

        if expected_total is not None and invoice.grand_total is not None:
            variance = abs(invoice.grand_total - expected_total)
            var_pct = (variance / expected_total * 100) if expected_total else Decimal(0)
            tol_abs = policy.tolerances.invoice_total_vs_expected.auto_approve_abs
            tol_pct = policy.tolerances.invoice_total_vs_expected.auto_approve_pct
            inputs = {
                "invoice": str(invoice.grand_total),
                "expected": str(expected_total),
                "variance": str(variance),
                "variance_pct": str(var_pct),
            }
            if variance <= tol_abs and var_pct <= tol_pct:
                findings.append(
                    _finding("AMOUNT_VARIANCE", "passed", None, None, inputs, "Within tolerance")
                )
            else:
                # high severity threshold is policy-driven, not hardcoded
                high_pct = policy.tolerances.invoice_total_vs_expected.high_severity_pct
                if var_pct > high_pct:
                    findings.append(
                        _finding(
                            "AMOUNT_VARIANCE",
                            "failed",
                            "AMOUNT_VARIANCE_HIGH",
                            _severity(policy, "AMOUNT_VARIANCE_HIGH"),
                            inputs,
                            "Variance high",
                        )
                    )
                else:
                    findings.append(
                        _finding(
                            "AMOUNT_VARIANCE",
                            "failed",
                            "AMOUNT_VARIANCE",
                            _severity(policy, "AMOUNT_VARIANCE"),
                            inputs,
                            "Variance outside band",
                        )
                    )
    else:
        findings.append(_finding("AMOUNT_VARIANCE", "skipped", None, None, {}, "No PO"))

    # LINE_UNMATCHED: every invoice line must map to a PO line when a PO is selected.
    if not pev.selected_po:
        findings.append(_finding("LINE_MATCHING", "skipped", None, None, {}, "No PO selected"))
    elif not (pev.po_lines or []):
        findings.append(
            _finding(
                "LINE_MATCHING",
                "passed",
                None,
                None,
                {"basis": "aggregate_total"},
                "Aggregate total comparison only",
            )
        )
    elif not (invoice.line_items or []):
        findings.append(
            _finding(
                "LINE_MATCHING",
                "passed",
                None,
                None,
                {"basis": "aggregate_total"},
                "No invoice lines; aggregate total comparison",
            )
        )
    else:
        unmatched = [index for index, match in enumerate(line_mapping) if match is None]
        if unmatched:
            findings.append(
                _finding(
                    "LINE_MATCHING",
                    "failed",
                    "LINE_UNMATCHED",
                    _severity(policy, "LINE_UNMATCHED"),
                    {"unmatched_line_indexes": unmatched},
                    "Unmatched invoice lines",
                )
            )
        else:
            findings.append(
                _finding("LINE_MATCHING", "passed", None, None, {}, "All lines matched")
            )

    # Determine decision
    failed = [f for f in findings if f.status == "failed"]
    if any(f.severity == "reject" for f in failed):
        decision = "REJECTED"
    elif failed:
        decision = "NEEDS_REVIEW"
    else:
        decision = "APPROVED"
    if decision == "APPROVED":
        findings.append(
            _finding("ALL_CHECKS", "passed", "ALL_CHECKS_PASSED", None, {}, "All checks passed")
        )

    result = DecisionResult(decision=decision, findings=findings)
    result.explanation = generate_explanation(result, invoice, evidence)
    return result
