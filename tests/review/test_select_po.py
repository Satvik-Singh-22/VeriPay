"""T3.3 human PO selection."""

from __future__ import annotations

import pathlib

import pytest

from app.db.repositories import InvoiceRepository
from app.policy.loader import get_active_policy
from app.review.errors import NotFoundError
from app.review.po_selection import select_po
from tests.support import fixtures
from tests.support.pipeline import load_reference, run_document


@pytest.fixture
def storage_root(tmp_path: pathlib.Path, monkeypatch) -> pathlib.Path:
    root = tmp_path / "storage"
    monkeypatch.setattr("app.storage.settings.storage_dir", str(root))
    return root


@pytest.mark.asyncio
async def test_select_po_persists_human_choice_and_reruns(
    session_factory, storage_root
) -> None:
    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.clean_text_exact_po(), policy)
        invoice = await InvoiceRepository(session).get(run.invoice_id)
        record = await select_po(
            session,
            invoice,
            policy,
            po_number="PO-50021",
            reason="matched the invoice PO",
            actor="reviewer",
        )
        await session.commit()
        assert record.evidence.po.selection_basis == "human"
        assert record.evidence.po.selected_po == "PO-50021"


@pytest.mark.asyncio
async def test_select_po_rejects_unknown_po(
    session_factory, storage_root
) -> None:
    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.clean_text_exact_po(), policy)
        invoice = await InvoiceRepository(session).get(run.invoice_id)
        with pytest.raises(NotFoundError):
            await select_po(
                session,
                invoice,
                policy,
                po_number="PO-DOES-NOT-EXIST",
                reason="trying a missing PO",
                actor="reviewer",
            )


@pytest.mark.asyncio
async def test_select_po_allows_a_po_not_in_candidates(
    session_factory, storage_root
) -> None:
    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.clean_text_exact_po(), policy)
        invoice = await InvoiceRepository(session).get(run.invoice_id)
        # PO-100000 is a real PO but not the scored candidate for this invoice.
        record = await select_po(
            session,
            invoice,
            policy,
            po_number="PO-100000",
            reason="reviewer override",
            actor="reviewer",
        )
        await session.commit()
        assert record.evidence.po.selected_po == "PO-100000"

        from sqlalchemy import select

        from app.db.models import ReviewAction
        from app.db.repositories import AuditRepository

        actions = list(
            (
                await session.execute(
                    select(ReviewAction).where(ReviewAction.invoice_id == run.invoice_id)
                )
            )
            .scalars()
            .all()
        )
        assert any(
            a.action == "select_po" and a.after_json["po_number"] == "PO-100000"
            for a in actions
        )
        events = await AuditRepository(session).list_for_invoice(run.invoice_id)
        assert any(e.stage == "select_po" for e in events)


@pytest.mark.asyncio
async def test_select_po_rejects_empty_reason(session_factory, storage_root) -> None:
    from app.review.errors import ReviewValidationError

    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.clean_text_exact_po(), policy)
        invoice = await InvoiceRepository(session).get(run.invoice_id)
        with pytest.raises(ReviewValidationError):
            await select_po(
                session,
                invoice,
                policy,
                po_number="PO-50021",
                reason="   ",
                actor="reviewer",
            )
