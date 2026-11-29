"""Tests for the T0.2 canonical invoice Pydantic schema and JSON Schema export."""

from __future__ import annotations

import json
import pathlib
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from app.contracts.invoice import (
    CanonicalInvoice,
    FieldEvidence,
    LineItem,
    Tax,
    TaxBreakdown,
    Vendor,
    export_json_schema,
    resolve_field_path,
)

SPEC_S7_EXAMPLE: dict[str, Any] = {
    "schema_version": 1,
    "document_type": "invoice",
    "vendor": {
        "name": "ABC Supplies Pvt Ltd",
        "address": None,
        "tax_id": "27AAAAA0000A1Z5",
        "bank_account": None,
    },
    "invoice_number": "INV-2026-1042",
    "invoice_date": "2026-11-15",
    "due_date": None,
    "po_number": "PO-50021",
    "currency": "INR",
    "payment_terms": None,
    "prices_tax_inclusive": False,
    "subtotal": 50000,
    "discount": None,
    "shipping": None,
    "tax": {
        "total": 9000,
        "breakdown": [{"type": "IGST", "rate": 18, "amount": 9000}],
    },
    "grand_total": 59000,
    "line_items": [
        {
            "description": "Office Chairs",
            "sku": None,
            "quantity": 10,
            "unit": "NOS",
            "unit_price": 5000,
            "discount": None,
            "tax_rate": 18,
            "tax_amount": 9000,
            "line_total": 59000,
        }
    ],
    "field_evidence": {
        "invoice_number": {
            "confidence": 0.98,
            "page": 1,
            "bbox": [0, 0, 0, 0],
            "method": "parser",
            "source_verified": True,
        }
    },
}


def test_valid_full_spec_example() -> None:
    """Spec s7 canonical invoice example validates cleanly."""
    invoice = CanonicalInvoice.model_validate(SPEC_S7_EXAMPLE)

    assert invoice.schema_version == 1
    assert invoice.document_type == "invoice"
    assert invoice.vendor.name == "ABC Supplies Pvt Ltd"
    assert invoice.vendor.tax_id == "27AAAAA0000A1Z5"
    assert invoice.invoice_number == "INV-2026-1042"
    assert invoice.invoice_date == date(2026, 11, 15)
    assert invoice.model_dump(mode="json")["invoice_date"] == "2026-11-15"
    assert invoice.po_number == "PO-50021"
    assert invoice.po_number_inferred is False
    assert invoice.currency == "INR"
    assert invoice.prices_tax_inclusive is False
    assert invoice.subtotal == Decimal("50000")
    assert invoice.discount is None
    assert invoice.shipping is None
    assert invoice.tax is not None
    assert invoice.tax.total == Decimal("9000")
    assert invoice.tax.breakdown == [
        TaxBreakdown(type="IGST", rate=Decimal("18"), amount=Decimal("9000"))
    ]
    assert invoice.grand_total == Decimal("59000")
    assert len(invoice.line_items) == 1
    assert invoice.line_items[0].description == "Office Chairs"
    assert invoice.line_items[0].quantity == Decimal("10")
    assert invoice.line_items[0].unit_price == Decimal("5000")
    assert invoice.line_items[0].line_total == Decimal("59000")
    assert invoice.field_evidence["invoice_number"].confidence == pytest.approx(0.98)
    assert invoice.field_evidence["invoice_number"].source_verified is True
    assert invoice.extraction_source == "machine"

    # Also validate round-trip from JSON string
    round_trip = CanonicalInvoice.model_validate_json(json.dumps(SPEC_S7_EXAMPLE))
    assert round_trip == invoice


def test_missing_mandatory_vendor_name_still_creates_model() -> None:
    """Missing vendor.name (and other mandatory fields) are allowed; engine flags them."""
    invoice = CanonicalInvoice(vendor=Vendor(name=None))

    assert invoice.vendor.name is None
    assert invoice.invoice_number is None
    assert invoice.invoice_date is None
    assert invoice.currency is None
    assert invoice.grand_total is None


def test_null_tax_distinct_from_zero_tax() -> None:
    """Null tax (not stated) must remain distinct from explicitly stated zero tax."""
    missing_tax = CanonicalInvoice(vendor=Vendor(name="Acme"))
    zero_tax = CanonicalInvoice(
        vendor=Vendor(name="Acme"),
        tax=Tax(total=Decimal("0"), breakdown=[]),
    )

    assert missing_tax.tax is None
    assert zero_tax.tax is not None
    assert zero_tax.tax.total == Decimal("0")
    assert missing_tax.model_dump(mode="json")["tax"] is None
    assert zero_tax.model_dump(mode="json")["tax"] == {"total": "0", "breakdown": []}


def test_null_discount_and_shipping_distinct_from_zero() -> None:
    """Null discount/shipping (not stated) must remain distinct from stated zero."""
    missing = CanonicalInvoice(
        vendor=Vendor(name="Acme"),
        line_items=[LineItem(description="Item A")],
    )
    stated_zero = CanonicalInvoice(
        vendor=Vendor(name="Acme"),
        discount=Decimal("0"),
        shipping=Decimal("0"),
        line_items=[LineItem(description="Item A", discount=Decimal("0"))],
    )

    assert missing.discount is None
    assert missing.shipping is None
    assert missing.line_items[0].discount is None

    assert stated_zero.discount == Decimal("0")
    assert stated_zero.shipping == Decimal("0")
    assert stated_zero.line_items[0].discount == Decimal("0")
    assert stated_zero.discount is not None


@pytest.mark.parametrize("bad_currency", ["us", "inr", "1234", "123", "USDD", "US", "", "IN1"])
def test_invalid_currency_code_raises_validation_error(bad_currency: str) -> None:
    """Non-ISO-4217 currency codes (not 3 uppercase ASCII letters) must fail validation."""
    with pytest.raises(ValidationError):
        CanonicalInvoice(vendor=Vendor(name="Acme"), currency=bad_currency)


@pytest.mark.parametrize("valid_currency", ["INR", "USD", None])
def test_valid_currency_codes_accepted(valid_currency: str | None) -> None:
    """Valid 3-letter uppercase alphabetic currency codes and None are accepted."""
    invoice = CanonicalInvoice(vendor=Vendor(name="Acme"), currency=valid_currency)
    assert invoice.currency == valid_currency


def test_negative_quantity_rejected_on_normal_invoice() -> None:
    """A normal invoice cannot have negative quantities or unit prices."""
    with pytest.raises(ValidationError, match="quantity must be >= 0"):
        CanonicalInvoice(
            vendor=Vendor(name="Acme"),
            line_items=[LineItem(description="Adjustment", quantity=Decimal("-2"))],
        )

    with pytest.raises(ValidationError, match="unit_price must be >= 0"):
        CanonicalInvoice(
            vendor=Vendor(name="Acme"),
            line_items=[LineItem(description="Adjustment", unit_price=Decimal("-1"))],
        )


def test_credit_note_allows_negative_totals() -> None:
    """Credit notes may carry negative totals without failing the invoice validator."""
    invoice = CanonicalInvoice(
        vendor=Vendor(name="Acme"),
        document_type="credit_note",
        subtotal=Decimal("-100"),
        grand_total=Decimal("-118"),
    )
    assert invoice.grand_total == Decimal("-118")


def test_non_invoice_document_type_accepted_by_schema() -> None:
    """Non-standard document types (e.g. credit_note) validate at schema layer."""
    invoice = CanonicalInvoice(vendor=Vendor(name="Acme"), document_type="credit_note")
    assert invoice.document_type == "credit_note"


@pytest.mark.parametrize("bad_document_type", ["Invoice", "credit-note", "other", ""])
def test_invalid_document_type_rejected(bad_document_type: str) -> None:
    """document_type is a closed Literal, not a free string."""
    with pytest.raises(ValidationError):
        CanonicalInvoice(vendor=Vendor(name="Acme"), document_type=bad_document_type)


@pytest.mark.parametrize("bad_source", ["machine ", "MACHINE", "llm", ""])
def test_invalid_extraction_source_rejected(bad_source: str) -> None:
    """extraction_source is a closed Literal, not a free string."""
    with pytest.raises(ValidationError):
        CanonicalInvoice(vendor=Vendor(name="Acme"), extraction_source=bad_source)


def test_extra_keys_are_rejected() -> None:
    """Stray top-level and nested keys fail loudly instead of being dropped."""
    with pytest.raises(ValidationError):
        CanonicalInvoice.model_validate(
            {"vendor": {"name": "Acme"}, "unexpected": "value"}
        )

    with pytest.raises(ValidationError):
        CanonicalInvoice.model_validate(
            {"vendor": {"name": "Acme", "unexpected": "value"}}
        )


@pytest.mark.parametrize("bad_date", ["15/11/2026", "2026-13-01", "not-a-date"])
def test_invalid_invoice_date_rejected(bad_date: str) -> None:
    """invoice_date is a date and rejects non-ISO or impossible values."""
    with pytest.raises(ValidationError):
        CanonicalInvoice(vendor=Vendor(name="Acme"), invoice_date=bad_date)


def test_bbox_must_be_empty_or_four_numbers() -> None:
    """bbox accepts [] or [x0, y0, x1, y1] only."""
    assert FieldEvidence(
        confidence=0.9, page=1, bbox=[], method="parser", source_verified=True
    ).bbox == []

    for bad_bbox in ([0.0, 0.0, 1.0], [0.0, 0.0, 1.0, 2.0, 3.0]):
        with pytest.raises(ValidationError, match="bbox must be empty"):
            FieldEvidence(
                confidence=0.9,
                page=1,
                bbox=bad_bbox,
                method="parser",
                source_verified=True,
            )


def test_field_path_convention_resolves() -> None:
    """Policy field paths resolve through nested models and list items."""
    assert resolve_field_path("vendor.name") is str
    assert resolve_field_path("line_items[].quantity") is Decimal
    with pytest.raises(ValueError, match="unknown field"):
        resolve_field_path("vendor.unknown")
    with pytest.raises(ValueError, match="not a list"):
        resolve_field_path("invoice_number[]")


def test_po_number_inferred_defaults_to_false() -> None:
    """po_number_inferred defaults to False and can be set to True."""
    default_invoice = CanonicalInvoice(vendor=Vendor(name="Acme"), po_number="PO-1")
    inferred_invoice = CanonicalInvoice(
        vendor=Vendor(name="Acme"),
        po_number="PO-1",
        po_number_inferred=True,
    )

    assert default_invoice.po_number_inferred is False
    assert inferred_invoice.po_number_inferred is True


def test_field_evidence_confidence_and_page_bounds() -> None:
    """FieldEvidence enforces 0.0 <= confidence <= 1.0 and page >= 1."""
    low_edge = FieldEvidence(confidence=0.0, page=1, method="ocr", source_verified=False)
    high_edge = FieldEvidence(
        confidence=1.0,
        page=2,
        bbox=[10.0, 20.0, 100.0, 40.0],
        method="parser",
        source_verified=True,
    )
    assert low_edge.confidence == 0.0
    assert low_edge.bbox == []
    assert high_edge.confidence == 1.0

    with pytest.raises(ValidationError):
        FieldEvidence(confidence=-0.01, page=1, method="ocr", source_verified=False)

    with pytest.raises(ValidationError):
        FieldEvidence(confidence=1.01, page=1, method="ocr", source_verified=False)

    with pytest.raises(ValidationError):
        FieldEvidence(confidence=0.5, page=0, method="ocr", source_verified=False)


def test_json_schema_export_and_exported_file() -> None:
    """JSON Schema export is valid JSON, matches disk artifact, and contains expected fields."""
    schema = export_json_schema()
    serialized = json.dumps(schema)
    parsed = json.loads(serialized)

    expected_top_fields = {
        "schema_version",
        "document_type",
        "vendor",
        "invoice_number",
        "invoice_date",
        "due_date",
        "po_number",
        "po_number_inferred",
        "currency",
        "payment_terms",
        "prices_tax_inclusive",
        "subtotal",
        "discount",
        "shipping",
        "tax",
        "grand_total",
        "line_items",
        "field_evidence",
        "extraction_id",
        "extraction_source",
    }
    assert expected_top_fields.issubset(set(parsed["properties"].keys()))
    assert parsed["title"] == "CanonicalInvoice"
    assert {"Vendor", "Tax", "TaxBreakdown", "LineItem", "FieldEvidence"}.issubset(
        set(parsed.get("$defs", {}).keys())
    )

    # Check exported file on disk matches export_json_schema()
    schema_file = (
        pathlib.Path(__file__).resolve().parents[2]
        / "app"
        / "contracts"
        / "invoice.schema.json"
    )
    assert schema_file.exists(), f"Missing exported schema at {schema_file}"
    disk_schema = json.loads(schema_file.read_text(encoding="utf-8"))
    assert disk_schema == parsed

    # Ensure every key in the Spec s7 example is declared in the schema properties
    assert set(SPEC_S7_EXAMPLE.keys()).issubset(set(disk_schema["properties"].keys()))
    assert set(SPEC_S7_EXAMPLE["vendor"].keys()).issubset(
        set(disk_schema["$defs"]["Vendor"]["properties"].keys())
    )
    assert set(SPEC_S7_EXAMPLE["tax"].keys()).issubset(
        set(disk_schema["$defs"]["Tax"]["properties"].keys())
    )
    assert set(SPEC_S7_EXAMPLE["line_items"][0].keys()).issubset(
        set(disk_schema["$defs"]["LineItem"]["properties"].keys())
    )
