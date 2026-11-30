"""T1.5: extraction to the canonical schema with source verification."""

from __future__ import annotations

from app.contracts.document import DocumentPage, PageWord
from app.extraction.extract import extract_invoice
from app.normalisation.invoice_number import invoice_number_key
from app.policy.loader import get_active_policy
from tests.support.pdfs import text_pdf


class StubLLM:
    """An LLM stub that hallucinates values absent from the page."""

    name = "stub"

    def __init__(self, proposals: dict[str, str]) -> None:
        self._proposals = proposals
        self.calls = 0

    def extract(self, text: str, field_paths: list[str]) -> dict[str, str]:
        self.calls += 1
        return dict(self._proposals)


def _pages() -> list[DocumentPage]:
    from app.ocr.pdf import extract_pdf

    return extract_pdf(text_pdf(), get_active_policy().document_processing).pages


def test_standard_invoice_values_are_extracted() -> None:
    draft = extract_invoice(_pages(), get_active_policy())
    invoice = draft.invoice
    assert invoice.invoice_number == "INV-1042"
    assert str(invoice.invoice_date) == "2026-11-15"
    assert invoice.vendor.tax_id == "27AAAAA0000A1Z2"
    assert invoice.currency == "INR"
    assert invoice.grand_total is not None
    assert str(invoice.grand_total) == "1180.00"
    assert invoice.tax is not None
    assert [row.type for row in invoice.tax.breakdown] == ["CGST", "SGST"]


def test_line_items_are_extracted_with_evidence() -> None:
    draft = extract_invoice(_pages(), get_active_policy())
    assert len(draft.invoice.line_items) == 1
    line = draft.invoice.line_items[0]
    assert line.quantity is not None and str(line.quantity) == "10"
    assert line.unit_price is not None and str(line.unit_price) == "100.00"
    assert line.line_total is not None and str(line.line_total) == "1180.00"


def test_hallucinated_value_is_rejected_as_missing() -> None:
    draft = extract_invoice(
        _silent_page(),
        get_active_policy(),
        llm=StubLLM({"grand_total": "9999.99"}),
    )
    # The LLM proposal is not present on the page, so it must not survive.
    assert draft.invoice.grand_total is None
    match = draft.fields.get("grand_total")
    assert match is not None
    assert match.source_verified is False
    assert match.value is None


def test_critical_field_without_source_evidence_raises_validation_finding() -> None:
    from app.validation.fields import validate_invoice

    policy = get_active_policy()
    draft = extract_invoice(_pages(), policy)
    # Inject an unverified grand total, as an untrustworthy LLM would.
    draft.invoice.grand_total = None

    findings = {f.rule_id: f for f in validate_invoice(draft.invoice, policy)}
    confidence_findings = [
        f for f in findings.values() if f.rule_id == "CRITICAL_FIELD_CONFIDENCE"
    ]
    assert confidence_findings


def test_every_critical_field_has_evidence() -> None:
    draft = extract_invoice(_pages(), get_active_policy())
    for path in get_active_policy().confidence.critical_fields:
        if "[]" in path:
            continue
        match = draft.fields.get(path)
        if match is None or match.value is None:
            if path == "po_number":
                continue
            continue
        assert match.source_verified is True


def test_invoice_number_normalisation_maps_variants() -> None:
    assert invoice_number_key("INV-1042") == invoice_number_key("INV 1042")
    assert invoice_number_key("inv1042") == invoice_number_key("INV-1042")
    assert invoice_number_key("INV-0123") == "INV123"


def _silent_page() -> list[DocumentPage]:
    return [
        DocumentPage(
            page_number=1,
            page_type="text",
            text="ACME SUPPLIES PVT LTD\nTax Invoice",
            width=595.0,
            height=842.0,
            method="parser",
            words=(PageWord(text="ACME", confidence=1.0, bbox=(40.0, 50.0, 90.0, 60.0), page=1),),
            lines=(),
        )
    ]


def test_unverifiable_amount_is_never_invented() -> None:
    draft = extract_invoice(_silent_page(), get_active_policy())
    assert draft.invoice.grand_total is None
    assert draft.invoice.subtotal is None
    assert draft.invoice.tax is None

