"""Every Spec s5 reason code is exercised by at least one focused test.

The baseline invoice/evidence pair is a clean, fully reconciling invoice that
produces APPROVED. Each test mutates exactly one input so the expected reason
code is unambiguous.
"""

from __future__ import annotations

import pathlib
from datetime import date
from decimal import Decimal

import pytest

import app.pipeline.runner as runner_module
from app.contracts.evidence import (
    DuplicateEvidence,
    DuplicateHit,
    Evidence,
    POCandidate,
    POEvidence,
    VendorEvidence,
)
from app.contracts.invoice import (
    CanonicalInvoice,
    FieldEvidence,
    LineItem,
    Tax,
    TaxBreakdown,
    Vendor,
)
from app.db.repositories import AuditRepository
from app.decision import decide
from app.pipeline.intake import IntakeError, receive_invoice
from app.pipeline.runner import run_invoice
from app.pipeline.stages import StageError
from app.policy.loader import get_active_policy
from tests.support.pdfs import text_pdf


def _baseline_invoice() -> CanonicalInvoice:
    return CanonicalInvoice(
        vendor=Vendor(name="ACME SUPPLIES"),
        invoice_number="INV-1042",
        invoice_date=date(2026, 11, 15),
        currency="INR",
        po_number="PO-1",
        subtotal=Decimal("1000"),
        tax=Tax(
            total=Decimal("180"),
            breakdown=[
                TaxBreakdown(type="CGST", rate=Decimal("9"), amount=Decimal("90")),
                TaxBreakdown(type="SGST", rate=Decimal("9"), amount=Decimal("90")),
            ],
        ),
        grand_total=Decimal("1180"),
        line_items=[
            LineItem(
                description="Widget",
                sku="S",
                quantity=Decimal("10"),
                unit="NOS",
                unit_price=Decimal("100"),
                tax_rate=Decimal("18"),
                tax_amount=Decimal("180"),
                line_total=Decimal("1000"),
            )
        ],
    )


def _baseline_evidence() -> Evidence:
    evidence = Evidence()
    evidence.vendor = VendorEvidence(
        matched_vendor_id="V-1",
        matched_vendor_name="ACME SUPPLIES",
        match_basis="exact",
        status="approved",
        tax_id_match=None,
    )
    evidence.po = POEvidence(
        po_number_on_invoice="PO-1",
        exact_match=True,
        selected_po="PO-1",
        selection_basis="exact",
        po_status="open",
        po_currency="INR",
        po_total_value=Decimal("1180"),
        po_tax_basis="exclusive",
        po_lines=[
            {
                "sku": "S",
                "description": "Widget",
                "ordered_qty": 10,
                "unit_price": 100,
                "tax_rate": 18,
            }
        ],
        remaining_amount=Decimal("5000"),
        remaining_qty=Decimal("100"),
    )
    return evidence


def _assert_reason(result, reason_code: str, decision: str) -> None:
    codes = [finding.reason_code for finding in result.findings if finding.status == "failed"]
    assert reason_code in codes, f"{reason_code} not in {codes}"
    assert result.decision == decision


def test_all_checks_passed_is_approved() -> None:
    result = decide(_baseline_invoice(), _baseline_evidence(), get_active_policy())
    assert result.decision == "APPROVED"
    assert any(f.reason_code == "ALL_CHECKS_PASSED" for f in result.findings)


def test_field_missing() -> None:
    invoice = _baseline_invoice()
    invoice.invoice_number = None
    result = decide(invoice, _baseline_evidence(), get_active_policy())
    _assert_reason(result, "FIELD_MISSING", "NEEDS_REVIEW")


def test_field_low_confidence() -> None:
    invoice = _baseline_invoice()
    invoice.field_evidence = {
        "grand_total": FieldEvidence(
            confidence=0.5, page=1, bbox=[], method="parser", source_verified=True
        )
    }
    result = decide(invoice, _baseline_evidence(), get_active_policy())
    _assert_reason(result, "FIELD_LOW_CONFIDENCE", "NEEDS_REVIEW")


def test_doc_type_unsupported() -> None:
    invoice = _baseline_invoice()
    invoice.document_type = "credit_note"
    result = decide(invoice, _baseline_evidence(), get_active_policy())
    _assert_reason(result, "DOC_TYPE_UNSUPPORTED", "NEEDS_REVIEW")


def test_vendor_unknown() -> None:
    evidence = _baseline_evidence()
    evidence.vendor = VendorEvidence(is_unknown=True)
    result = decide(_baseline_invoice(), evidence, get_active_policy())
    _assert_reason(result, "VENDOR_UNKNOWN", "NEEDS_REVIEW")


def test_vendor_pending() -> None:
    evidence = _baseline_evidence()
    evidence.vendor.status = "pending"
    result = decide(_baseline_invoice(), evidence, get_active_policy())
    _assert_reason(result, "VENDOR_PENDING", "NEEDS_REVIEW")


def test_vendor_blocked_is_rejected() -> None:
    evidence = _baseline_evidence()
    evidence.vendor.status = "blocked"
    result = decide(_baseline_invoice(), evidence, get_active_policy())
    _assert_reason(result, "VENDOR_BLOCKED", "REJECTED")


def test_vendor_po_mismatch() -> None:
    evidence = _baseline_evidence()
    evidence.po.vendor_mismatch = True
    result = decide(_baseline_invoice(), evidence, get_active_policy())
    _assert_reason(result, "VENDOR_PO_MISMATCH", "NEEDS_REVIEW")


def test_vendor_tax_id_mismatch() -> None:
    evidence = _baseline_evidence()
    evidence.vendor.tax_id_match = False
    result = decide(_baseline_invoice(), evidence, get_active_policy())
    _assert_reason(result, "VENDOR_TAXID_MISMATCH", "NEEDS_REVIEW")


def test_bank_details_changed() -> None:
    evidence = _baseline_evidence()
    evidence.vendor.bank_details_changed = True
    result = decide(_baseline_invoice(), evidence, get_active_policy())
    _assert_reason(result, "BANK_DETAILS_CHANGED", "NEEDS_REVIEW")


def test_po_not_found() -> None:
    invoice = _baseline_invoice()
    invoice.po_number = None
    result = decide(invoice, Evidence(), get_active_policy())
    _assert_reason(result, "PO_NOT_FOUND", "NEEDS_REVIEW")


def test_po_ambiguous() -> None:
    evidence = _baseline_evidence()
    evidence.po = POEvidence(
        exact_match=False,
        selected_po=None,
        candidates=[POCandidate(po_number="PO-A", score=0.91, rank=1)],
        ambiguous=True,
    )
    result = decide(_baseline_invoice(), evidence, get_active_policy())
    _assert_reason(result, "PO_AMBIGUOUS", "NEEDS_REVIEW")


def test_po_multiple_referenced() -> None:
    evidence = _baseline_evidence()
    evidence.po.multiple_referenced = True
    result = decide(_baseline_invoice(), evidence, get_active_policy())
    _assert_reason(result, "PO_MULTIPLE_REFERENCED", "NEEDS_REVIEW")


def test_po_cancelled_is_rejected() -> None:
    evidence = _baseline_evidence()
    evidence.po.po_status = "cancelled"
    result = decide(_baseline_invoice(), evidence, get_active_policy())
    _assert_reason(result, "PO_CANCELLED", "REJECTED")


def test_po_not_open() -> None:
    evidence = _baseline_evidence()
    evidence.po.po_status = "closed"
    result = decide(_baseline_invoice(), evidence, get_active_policy())
    _assert_reason(result, "PO_NOT_OPEN", "NEEDS_REVIEW")


def test_po_exhausted() -> None:
    evidence = _baseline_evidence()
    evidence.po.remaining_amount = Decimal("0")
    result = decide(_baseline_invoice(), evidence, get_active_policy())
    _assert_reason(result, "PO_EXHAUSTED", "NEEDS_REVIEW")


def test_currency_mismatch() -> None:
    evidence = _baseline_evidence()
    evidence.po.po_currency = "USD"
    result = decide(_baseline_invoice(), evidence, get_active_policy())
    _assert_reason(result, "CURRENCY_MISMATCH", "NEEDS_REVIEW")


def test_duplicate_confirmed_is_rejected() -> None:
    evidence = _baseline_evidence()
    evidence.duplicates = DuplicateEvidence(
        hits=[DuplicateHit(invoice_id="other", classification="exact")]
    )
    result = decide(_baseline_invoice(), evidence, get_active_policy())
    _assert_reason(result, "DUPLICATE_CONFIRMED", "REJECTED")


def test_duplicate_likely() -> None:
    evidence = _baseline_evidence()
    evidence.duplicates = DuplicateEvidence(
        hits=[DuplicateHit(invoice_id="other", classification="likely")]
    )
    result = decide(_baseline_invoice(), evidence, get_active_policy())
    _assert_reason(result, "DUPLICATE_LIKELY", "NEEDS_REVIEW")


def test_invoice_number_reused() -> None:
    evidence = _baseline_evidence()
    evidence.duplicates = DuplicateEvidence(
        hits=[DuplicateHit(invoice_id="other", classification="number_reuse")]
    )
    result = decide(_baseline_invoice(), evidence, get_active_policy())
    _assert_reason(result, "INVOICE_NUMBER_REUSED", "NEEDS_REVIEW")


def test_tax_invalid() -> None:
    invoice = _baseline_invoice()
    invoice.vendor.tax_id = "123"
    result = decide(invoice, _baseline_evidence(), get_active_policy())
    _assert_reason(result, "TAX_INVALID", "NEEDS_REVIEW")


def test_arithmetic_mismatch() -> None:
    invoice = _baseline_invoice()
    invoice.line_items[0].line_total = Decimal("2000")
    result = decide(invoice, _baseline_evidence(), get_active_policy())
    _assert_reason(result, "ARITHMETIC_MISMATCH", "NEEDS_REVIEW")


def _variance_case(grand_total: Decimal) -> tuple[CanonicalInvoice, Evidence]:
    invoice = CanonicalInvoice(
        vendor=Vendor(name="ACME SUPPLIES"),
        invoice_number="INV-VAR",
        invoice_date=date(2026, 11, 15),
        currency="INR",
        po_number="PO-V",
        subtotal=grand_total,
        grand_total=grand_total,
        line_items=[
            LineItem(
                description="Widget",
                quantity=Decimal("1"),
                unit_price=grand_total,
                line_total=grand_total,
            )
        ],
    )
    evidence = Evidence()
    evidence.vendor = VendorEvidence(
        matched_vendor_id="V-1", status="approved", tax_id_match=None
    )
    evidence.po = POEvidence(
        exact_match=True,
        selected_po="PO-V",
        po_status="open",
        po_currency="INR",
        po_total_value=Decimal("1180"),
        po_tax_basis="exclusive",
        po_lines=[
            {
                "sku": "S",
                "description": "Widget",
                "ordered_qty": 1,
                "unit_price": 1000,
                "tax_rate": 18,
            }
        ],
        remaining_amount=Decimal("5000"),
        remaining_qty=Decimal("100"),
    )
    return invoice, evidence


def test_amount_variance_inside_high_band() -> None:
    invoice, evidence = _variance_case(Decimal("1220"))
    result = decide(invoice, evidence, get_active_policy())
    _assert_reason(result, "AMOUNT_VARIANCE", "NEEDS_REVIEW")


def test_amount_variance_high() -> None:
    invoice, evidence = _variance_case(Decimal("1500"))
    result = decide(invoice, evidence, get_active_policy())
    _assert_reason(result, "AMOUNT_VARIANCE_HIGH", "NEEDS_REVIEW")


def test_qty_exceeds_remaining() -> None:
    evidence = _baseline_evidence()
    evidence.po.remaining_qty = Decimal("5")
    result = decide(_baseline_invoice(), evidence, get_active_policy())
    _assert_reason(result, "QTY_EXCEEDS_REMAINING", "NEEDS_REVIEW")


def test_amount_exceeds_remaining() -> None:
    evidence = _baseline_evidence()
    evidence.po.remaining_amount = Decimal("500")
    result = decide(_baseline_invoice(), evidence, get_active_policy())
    _assert_reason(result, "AMOUNT_EXCEEDS_REMAINING", "NEEDS_REVIEW")


def test_line_unmatched() -> None:
    invoice = CanonicalInvoice(
        vendor=Vendor(name="ACME SUPPLIES"),
        invoice_number="INV-LINES",
        invoice_date=date(2026, 11, 15),
        currency="INR",
        po_number="PO-L",
        subtotal=Decimal("200"),
        grand_total=Decimal("200"),
        line_items=[
            LineItem(description="Alpha", quantity=Decimal("1"), unit_price=Decimal("100")),
            LineItem(description="Beta", quantity=Decimal("1"), unit_price=Decimal("100")),
        ],
    )
    evidence = Evidence()
    evidence.vendor = VendorEvidence(matched_vendor_id="V-1", status="approved")
    evidence.po = POEvidence(
        exact_match=True,
        selected_po="PO-L",
        po_status="open",
        po_currency="INR",
        po_total_value=Decimal("100"),
        po_tax_basis="exclusive",
        po_lines=[
            {
                "sku": "S",
                "description": "Widget",
                "ordered_qty": 1,
                "unit_price": 100,
                "tax_rate": 0,
            }
        ],
        remaining_amount=Decimal("5000"),
        remaining_qty=Decimal("100"),
    )
    result = decide(invoice, evidence, get_active_policy())
    _assert_reason(result, "LINE_UNMATCHED", "NEEDS_REVIEW")


@pytest.mark.asyncio
async def test_input_unreadable_file(session_factory, tmp_path: pathlib.Path, monkeypatch) -> None:
    monkeypatch.setattr("app.storage.settings.storage_dir", str(tmp_path / "var"))
    async with session_factory() as session:
        with pytest.raises(IntakeError) as excinfo:
            await receive_invoice(session, b"not a pdf at all", get_active_policy())
        assert excinfo.value.reason_code == "INPUT_UNREADABLE_FILE"


@pytest.mark.asyncio
async def test_extraction_failed_is_audited(
    session_factory, tmp_path: pathlib.Path, monkeypatch
) -> None:
    monkeypatch.setattr("app.storage.settings.storage_dir", str(tmp_path / "var"))
    original = runner_module.run_stage

    async def failing(session, invoice, stage, policy, *, ocr_engine=None):
        raise StageError(stage, "simulated failure")

    runner_module.run_stage = failing
    try:
        async with session_factory() as session:
            intake = await receive_invoice(session, text_pdf(), get_active_policy())
            outcomes = await run_invoice(session, intake.invoice_id, get_active_policy())
            assert outcomes[-1].status == "failed"

            events = await AuditRepository(session).list_for_invoice(intake.invoice_id)
            assert events[-1].result == "failed"
            # The failure is injected at the first stage, so the operational
            # code is the intake code (T4.2 stage-specific error mapping).
            assert events[-1].detail_json["reason_code"] == "INTAKE_FAILED"
    finally:
        runner_module.run_stage = original
