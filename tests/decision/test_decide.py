"""Tests for T2.5 pure decision engine."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.contracts.evidence import Evidence, POEvidence
from app.contracts.invoice import CanonicalInvoice, Vendor
from app.decision import decide
from app.policy.loader import get_active_policy


def test_edge_case_4_approved_variance_2():
    invoice = CanonicalInvoice(
        vendor=Vendor(name="V"),
        invoice_number="INV-1",
        invoice_date=date(2026, 1, 1),
        currency="INR",
        grand_total=Decimal(11802),
        po_number="PO-1",
        line_items=[],
    )
    evidence = Evidence()
    evidence.po = POEvidence(
        selected_po="PO-1",
        po_status="open",
        po_currency="INR",
        po_total_value=Decimal(11800),
        po_tax_basis="exclusive",
        po_lines=[
            {"sku": "A", "description": "x", "ordered_qty": 10, "unit_price": 1000, "tax_rate": 18}
        ],
    )
    invoice.line_items = []  # no lines; fallback to PO total
    # Make invoice total 11802 vs expected 11800
    res = decide(invoice, evidence, get_active_policy())
    # variance 2 within abs 50 -> approved
    assert res.decision == "APPROVED"


def test_determinism():
    invoice = CanonicalInvoice(
        vendor=Vendor(name="V"),
        invoice_number="INV",
        invoice_date=date(2026, 1, 1),
        currency="INR",
        grand_total=Decimal(100),
    )
    ev = Evidence()
    r1 = decide(invoice, ev, get_active_policy())
    r2 = decide(invoice, ev, get_active_policy())
    assert r1.decision == r2.decision
    assert len(r1.findings) == len(r2.findings)


def test_blocked_vendor_rejected():
    from app.contracts.evidence import VendorEvidence

    invoice = CanonicalInvoice(
        vendor=Vendor(name="V"),
        invoice_number="INV",
        invoice_date=date(2026, 1, 1),
        currency="INR",
        grand_total=Decimal(100),
    )
    ev = Evidence()
    ev.vendor = VendorEvidence(is_unknown=False, status="blocked", matched_vendor_id="x")
    res = decide(invoice, ev, get_active_policy())
    assert res.decision == "REJECTED"
    assert any(f.reason_code == "VENDOR_BLOCKED" for f in res.findings)


def test_no_imports_db():
    import app.decision.decide as m

    src = open(m.__file__).read() if hasattr(m, "__file__") else ""
    assert "app.db" not in src
    assert "app.extraction" not in src
