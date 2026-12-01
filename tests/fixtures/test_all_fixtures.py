"""T4.4: every labelled fixture is populated and the metrics are meaningful."""

from __future__ import annotations

import pathlib

import pytest

from scripts.run_fixtures import (
    DocumentOutcome,
    compute_metrics,
    load_descriptors,
    render_report,
    run_all,
)
from tests.support import fixtures

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
EXPECTED_DIR = REPO_ROOT / "fixtures" / "expected"
CORPUS_DIR = REPO_ROOT / "fixtures" / "corpus"


def _descriptors() -> tuple[list[dict], list[dict]]:
    return (
        load_descriptors(EXPECTED_DIR, source="spec"),
        load_descriptors(CORPUS_DIR, source="corpus"),
    )


def test_every_spec_fixture_has_canonical_expectations() -> None:
    spec, _ = _descriptors()
    assert len(spec) == 16
    for descriptor in spec:
        assert descriptor["stub"] is False, descriptor["fixture_id"]
        assert descriptor["documents"], descriptor["fixture_id"]
        for document in descriptor["documents"]:
            expected = document["expected"]
            assert expected["decisions"]
            assert expected["reason_codes"]
            if "expected_intake_error" in document:
                assert document["expected_intake_error"] == "INPUT_UNREADABLE_FILE"
                assert document["expected_canonical"] is None
            else:
                canonical = document["expected_canonical"]
                assert canonical is not None, document["document"]
                assert canonical["document_type"] in {"invoice", "credit_note"}
                assert set(canonical) >= {
                    "vendor_name",
                    "invoice_number",
                    "invoice_date",
                    "po_number",
                    "currency",
                    "subtotal",
                    "tax_total",
                    "grand_total",
                    "line_items",
                }


def test_extended_corpus_reaches_at_least_32_labelled_documents() -> None:
    spec, corpus = _descriptors()
    assert len(corpus) >= 16
    for descriptor in corpus:
        assert descriptor["stub"] is False
        assert descriptor["documents"]
    spec_documents = sum(len(d["documents"]) for d in spec)
    corpus_documents = sum(len(d["documents"]) for d in corpus)
    assert spec_documents + corpus_documents >= 32


def test_builders_and_document_names_line_up_with_descriptors() -> None:
    spec, corpus = _descriptors()
    for descriptor in spec:
        fixture_id = descriptor["fixture_id"]
        assert len(descriptor["documents"]) == len(fixtures.FIXTURE_BUILDERS[fixture_id])
        assert len(descriptor["documents"]) == len(fixtures.FIXTURE_DOCUMENT_NAMES[fixture_id])
        assert [d["document"] for d in descriptor["documents"]] == list(
            fixtures.FIXTURE_DOCUMENT_NAMES[fixture_id]
        )
    for descriptor in corpus:
        fixture_id = descriptor["fixture_id"]
        assert len(descriptor["documents"]) == len(fixtures.CORPUS_BUILDERS[fixture_id])
        assert len(descriptor["documents"]) == len(fixtures.CORPUS_DOCUMENT_NAMES[fixture_id])
        assert [d["document"] for d in descriptor["documents"]] == list(
            fixtures.CORPUS_DOCUMENT_NAMES[fixture_id]
        )


def _outcome(
    *,
    expected_decision: str,
    actual_decision: str,
    expected_codes: tuple[str, ...] = (),
    actual_codes: tuple[str, ...] = (),
    canonical: dict | None = None,
    expected_canonical: dict | None = None,
) -> DocumentOutcome:
    return DocumentOutcome(
        fixture_id="synthetic",
        source="test",
        document="synthetic.pdf",
        expected_decisions=(expected_decision,),
        expected_reason_codes=expected_codes,
        expected_intake_error=None,
        expected_canonical=expected_canonical,
        actual_decision=actual_decision,
        actual_reason_codes=actual_codes,
        actual_canonical=canonical,
        duration_ms=10.0,
    )


def _canonical(
    *,
    vendor: str = "V",
    number: str = "INV-1",
    date: str = "2026-11-15",
    po: str = "PO-1",
    currency: str = "INR",
    total: str = "100.00",
    subtotal: str = "90.00",
    tax: str = "10.00",
) -> dict:
    return {
        "vendor_name": vendor,
        "invoice_number": number,
        "invoice_date": date,
        "po_number": po,
        "currency": currency,
        "grand_total": total,
        "subtotal": subtotal,
        "tax_total": tax,
    }


def test_false_approval_rate_is_the_primary_metric() -> None:
    outcomes = [
        _outcome(expected_decision="APPROVED", actual_decision="APPROVED",
                 expected_codes=("ALL_CHECKS_PASSED",), actual_codes=("ALL_CHECKS_PASSED",)),
        _outcome(expected_decision="NEEDS_REVIEW", actual_decision="APPROVED"),
        _outcome(expected_decision="REJECTED", actual_decision="REJECTED"),
        _outcome(expected_decision="NEEDS_REVIEW", actual_decision="NEEDS_REVIEW"),
    ]
    metrics = compute_metrics(outcomes)
    assert metrics.false_approval_rate == pytest.approx(0.25)
    assert metrics.auto_approval_rate == pytest.approx(0.5)
    assert metrics.review_rate == pytest.approx(0.25)


def test_duplicate_precision_and_recall_are_computed_separately() -> None:
    duplicate = ("DUPLICATE_CONFIRMED",)
    outcomes = [
        _outcome(expected_decision="REJECTED", actual_decision="REJECTED",
                 expected_codes=duplicate, actual_codes=duplicate),
        _outcome(expected_decision="APPROVED", actual_decision="NEEDS_REVIEW",
                 actual_codes=("DUPLICATE_LIKELY",)),
        _outcome(expected_decision="NEEDS_REVIEW", actual_decision="NEEDS_REVIEW",
                 expected_codes=duplicate),
    ]
    metrics = compute_metrics(outcomes)
    assert metrics.duplicate_precision == pytest.approx(0.5)
    assert metrics.duplicate_recall == pytest.approx(0.5)


def test_field_accuracy_uses_canonical_expectations() -> None:
    expected = _canonical()
    actual = {**_canonical(), "grand_total": "999.00", "tax_total": "1.00"}
    metrics = compute_metrics(
        [
            _outcome(
                expected_decision="APPROVED",
                actual_decision="APPROVED",
                expected_codes=("ALL_CHECKS_PASSED",),
                actual_codes=("ALL_CHECKS_PASSED",),
                expected_canonical=expected,
                canonical=actual,
            )
        ]
    )
    assert metrics.critical_field_accuracy == pytest.approx(5 / 6)
    assert metrics.financial_accuracy == pytest.approx(1 / 3)
    assert metrics.po_match_accuracy == pytest.approx(1.0)


def test_report_lists_failures_and_the_false_approval_rate() -> None:
    outcomes = [
        _outcome(expected_decision="APPROVED", actual_decision="APPROVED",
                 expected_codes=("ALL_CHECKS_PASSED",), actual_codes=("ALL_CHECKS_PASSED",)),
        _outcome(expected_decision="NEEDS_REVIEW", actual_decision="APPROVED"),
    ]
    outcomes[1].failures.append("decision 'APPROVED' not in ['NEEDS_REVIEW']")
    metrics = compute_metrics(outcomes)
    report = render_report(outcomes, metrics)
    assert "50.00%" in report
    assert "False approval rate" in report
    assert "FAIL" in report


async def test_full_fixture_run_passes_with_zero_false_approvals() -> None:
    outcomes, metrics = await run_all()
    failures = [outcome for outcome in outcomes if not outcome.passed]
    assert failures == [], [(o.fixture_id, o.failures) for o in failures]
    assert metrics.total_documents >= 32
    assert metrics.false_approval_rate == 0.0
    assert metrics.critical_field_accuracy == pytest.approx(1.0)
    assert metrics.po_match_accuracy == pytest.approx(1.0)
    assert metrics.duplicate_precision == pytest.approx(1.0)
    assert metrics.duplicate_recall == pytest.approx(1.0)
    assert metrics.financial_accuracy == pytest.approx(1.0)


def test_expected_and_corpus_ids_are_distinct() -> None:
    spec, corpus = _descriptors()
    spec_ids = {descriptor["fixture_id"] for descriptor in spec}
    corpus_ids = {descriptor["fixture_id"] for descriptor in corpus}
    assert spec_ids.isdisjoint(corpus_ids)
    all_documents = [
        document["document"]
        for descriptor in [*spec, *corpus]
        for document in descriptor["documents"]
    ]
    assert len(all_documents) == len(set(all_documents))
