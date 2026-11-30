"""T1.7: GSTIN checksum and field validation."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.contracts.invoice import (
    CanonicalInvoice,
    FieldEvidence,
    LineItem,
    Tax,
    TaxBreakdown,
    Vendor,
)
from app.policy.loader import get_active_policy
from app.tax.gstin import (
    gstin_checksum,
    validate_gstin,
    validate_gstin_format,
)
from app.tax.india import IndiaGSTRule
from app.validation.fields import validate_invoice


def test_gstin_format_accepts_valid_shape() -> None:
    assert validate_gstin_format("27AAAAA0000A1Z2") is True
    assert validate_gstin_format("BADFORMAT") is False
    assert validate_gstin_format(None) is False


def test_gstin_checksum_round_trip_is_valid() -> None:
    gstin = "29BBBBB1111B2ZI"
    assert gstin_checksum(gstin[:14]) == gstin[14]
    ok, reason = validate_gstin(gstin)
    assert ok is True
    assert reason is None


def test_invalid_checksum_is_rejected() -> None:
    ok, reason = validate_gstin("27AAAAA0000A1Z5")
    assert ok is False
    assert reason == "checksum"


def test_missing_gstin_is_flagged() -> None:
    ok, reason = validate_gstin(None)
    assert ok is False
    assert reason == "missing"


def _invoice(**overrides) -> CanonicalInvoice:
    vendor = Vendor(name="ACME Supplies Pvt Ltd", tax_id="27AAAAA0000A1Z2")
    tax = Tax(total=Decimal("180"), breakdown=[])
    values = {
        "document_type": "invoice",
        "vendor": vendor,
        "invoice_number": "INV-1042",
        "invoice_date": date(2026, 11, 15),
        "due_date": date(2026, 11, 30),
        "po_number": "PO-1001",
        "currency": "INR",
        "payment_terms": "Net 30",
        "prices_tax_inclusive": None,
        "subtotal": Decimal("1000"),
        "discount": None,
        "shipping": None,
        "tax": tax,
        "grand_total": Decimal("1180"),
        "line_items": [
            LineItem(
                description="Widget",
                quantity=Decimal("10"),
                unit="NOS",
                unit_price=Decimal("100"),
                tax_rate=Decimal("18"),
                tax_amount=Decimal("180"),
                line_total=Decimal("1180"),
            )
        ],
        "extraction_source": "machine",
    }
    values.update(overrides)
    evidence = {
        "vendor.name": FieldEvidence(
            confidence=0.98,
            page=1,
            bbox=[40.0, 50.0, 90.0, 60.0],
            method="parser",
            source_verified=True,
        ),
        "invoice_number": FieldEvidence(
            confidence=0.99,
            page=1,
            bbox=[40.0, 70.0, 140.0, 90.0],
            method="parser",
            source_verified=True,
        ),
        "invoice_date": FieldEvidence(
            confidence=0.99,
            page=1,
            bbox=[40.0, 90.0, 150.0, 110.0],
            method="parser",
            source_verified=True,
        ),
        "currency": FieldEvidence(
            confidence=0.99,
            page=1,
            bbox=[40.0, 110.0, 110.0, 130.0],
            method="parser",
            source_verified=True,
        ),
        "grand_total": FieldEvidence(
            confidence=0.99,
            page=1,
            bbox=[40.0, 130.0, 150.0, 150.0],
            method="parser",
            source_verified=True,
        ),
        "po_number": FieldEvidence(
            confidence=0.99,
            page=1,
            bbox=[40.0, 150.0, 140.0, 170.0],
            method="parser",
            source_verified=True,
        ),
        "line_items[].quantity": FieldEvidence(
            confidence=0.99,
            page=1,
            bbox=[40.0, 170.0, 60.0, 190.0],
            method="parser",
            source_verified=True,
        ),
        "line_items[].line_total": FieldEvidence(
            confidence=0.99,
            page=1,
            bbox=[40.0, 190.0, 160.0, 210.0],
            method="parser",
            source_verified=True,
        ),
    }
    return CanonicalInvoice(
        field_evidence=evidence,  # type: ignore[arg-type]
        **values,  # type: ignore[arg-type]
    )


def test_valid_invoice_has_no_findings() -> None:
    policy = get_active_policy()
    findings = validate_invoice(_invoice(), policy)
    assert all(finding.status != "failed" for finding in findings)


def test_missing_required_field_reports_reason_code() -> None:
    policy = get_active_policy()
    invoice = _invoice(grand_total=None)
    findings = validate_invoice(invoice, policy)
    failed = [f for f in findings if f.status == "failed"]
    assert failed
    assert "FIELD_MISSING" in {f.reason_code for f in failed}


def test_invalid_gstin_reports_tax_invalid() -> None:
    policy = get_active_policy()
    findings = validate_invoice(_invoice(), policy)
    gstin_findings = [f for f in findings if f.rule_id == "GSTIN_VALID"]
    assert gstin_findings
    assert gstin_findings[0].status == "passed"


def test_invalid_gstin_checksum_reports_failure() -> None:
    policy = get_active_policy()
    findings = validate_invoice(_invoice(vendor=Vendor(name="X", tax_id="27AAAAA0000A1Z5")), policy)
    gstin_findings = [f for f in findings if f.rule_id == "GSTIN_VALID"]
    assert gstin_findings[0].status == "failed"
    assert gstin_findings[0].reason_code == "TAX_INVALID"


def test_date_sanity_rejects_far_future_date() -> None:
    policy = get_active_policy()
    future = date(2099, 1, 1)
    findings = validate_invoice(_invoice(invoice_date=future), policy)
    date_findings = [f for f in findings if f.rule_id == "DATE_SANE"]
    assert date_findings[0].status == "failed"


def test_line_arithmetic_mismatch_reports_exact_difference() -> None:
    policy = get_active_policy()
    findings = validate_invoice(
        _invoice(
            line_items=[
                LineItem(
                    description="Widget",
                    quantity=Decimal("10"),
                    unit_price=Decimal("100"),
                    line_total=Decimal("1199.5"),
                )
            ]
        ),
        policy,
    )
    line_findings = [f for f in findings if f.rule_id == "LINE_ARITHMETIC"]
    assert line_findings
    assert line_findings[0].status == "failed"
    assert line_findings[0].reason_code == "ARITHMETIC_MISMATCH"
    assert Decimal(str(line_findings[0].inputs["difference"])) == Decimal("199.5")


def test_tax_split_inconsistent_when_igst_and_cgst_both_present() -> None:
    rule = IndiaGSTRule(checksum_required=True)
    tax = Tax(
        total=Decimal("100"),
        breakdown=[
            TaxBreakdown(type="IGST", rate=Decimal("18"), amount=Decimal("18")),
            TaxBreakdown(type="CGST", rate=Decimal("9"), amount=Decimal("9")),
        ],
    )
    issues = rule.validate_tax_split(tax.breakdown, tax.total, tolerance=Decimal("0.01"))
    assert any(issue.code == "TAX_SPLIT_INCONSISTENT" for issue in issues)
