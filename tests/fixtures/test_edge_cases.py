"""End-to-end runs of the Spec s11 edge-case fixtures (M2 exit gate).

The documents are generated on the fly by ``tests.support.fixtures`` and the
reference vendors/POs come from ``fixtures/reference``, so these tests exercise
the real pipeline rather than hand-built evidence.
"""

from __future__ import annotations

import pathlib

import pytest

from app.policy.loader import get_active_policy
from tests.support import fixtures
from tests.support.pipeline import load_reference, run_document


@pytest.fixture
def storage_root(tmp_path: pathlib.Path, monkeypatch) -> pathlib.Path:
    root = tmp_path / "storage"
    monkeypatch.setattr("app.storage.settings.storage_dir", str(root))
    return root


@pytest.fixture
def policy():
    return get_active_policy()


async def test_clean_text_exact_po_is_approved(session_factory, storage_root, policy) -> None:
    """Fixture 1: a clean text invoice with an exact PO is auto-approved."""
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.clean_text_exact_po(), policy)

    assert run.decision == "APPROVED"
    assert run.failed_reason_codes == []
    assert "ALL_CHECKS_PASSED" in run.reason_codes
    assert run.canonical.grand_total is not None
    assert str(run.canonical.grand_total) == "59000.00"


async def test_edge_case_1_scanned_partly_unreadable_needs_review(
    session_factory, storage_root, policy
) -> None:
    """Edge case 1: unreadable fields stay null and force review, never invented."""
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.scanned_partly_unreadable(), policy)

    assert run.decision == "NEEDS_REVIEW"
    assert "FIELD_MISSING" in run.failed_reason_codes
    assert "PO_NOT_FOUND" in run.failed_reason_codes
    # Nothing is invented: no total, no PO and no usable invoice number.
    assert run.canonical.grand_total is None
    assert run.canonical.po_number is None
    assert run.canonical.invoice_number is None


async def test_edge_case_2_split_po_exhausts_balance(
    session_factory, storage_root, policy
) -> None:
    """Edge case 2: 60,000 + 40,000 reserve PO-100000; 10,000 sees PO_EXHAUSTED."""
    async with session_factory() as session:
        await load_reference(session)
        first = await run_document(session, fixtures.split_po_invoice(60, 60000), policy)
        second = await run_document(session, fixtures.split_po_invoice(40, 40000), policy)
        third = await run_document(session, fixtures.split_po_invoice(10, 10000), policy)

    assert first.decision == "APPROVED"
    assert second.decision == "APPROVED"
    assert third.decision == "NEEDS_REVIEW"
    assert "PO_EXHAUSTED" in third.failed_reason_codes


async def test_edge_case_3_duplicate_rescan_is_flagged(
    session_factory, storage_root, policy
) -> None:
    """Edge case 3: the same invoice with a differently formatted number is caught."""
    async with session_factory() as session:
        await load_reference(session)
        original = await run_document(session, fixtures.clean_text_exact_po(), policy)
        rescan = await run_document(session, fixtures.duplicate_rescan(), policy)

    assert original.decision == "APPROVED"
    assert rescan.decision in {"REJECTED", "NEEDS_REVIEW"}
    assert {"DUPLICATE_CONFIRMED", "DUPLICATE_LIKELY"} & set(rescan.failed_reason_codes)


async def test_edge_case_4_small_variance_is_approved(
    session_factory, storage_root, policy
) -> None:
    """Edge case 4: 11,802 against an expected 11,800 is approved with variance 2."""
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.tax_inclusive_variance(), policy)

    assert run.decision == "APPROVED"
    assert run.failed_reason_codes == []
    assert run.canonical.grand_total is not None
    assert str(run.canonical.grand_total) == "11802.00"
