"""T3.3 resolution: roles, threshold, self-approval and reservation transitions."""

from __future__ import annotations

import pathlib

import pytest
from sqlalchemy import select

from app.db.models import POReservation
from app.db.repositories import InvoiceRepository
from app.policy.loader import get_active_policy
from app.review.errors import ForbiddenError
from app.review.resolution import resolve
from tests.support import fixtures
from tests.support.pipeline import load_reference, run_document


@pytest.fixture
def storage_root(tmp_path: pathlib.Path, monkeypatch) -> pathlib.Path:
    root = tmp_path / "storage"
    monkeypatch.setattr("app.storage.settings.storage_dir", str(root))
    return root


@pytest.mark.asyncio
async def test_reviewer_cannot_approve(session_factory, storage_root) -> None:
    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.clean_text_exact_po(), policy)
        invoice = await InvoiceRepository(session).get(run.invoice_id)
        with pytest.raises(ForbiddenError):
            await resolve(
                session,
                invoice,
                policy,
                action="approve",
                reason="looks good",
                actor="reviewer",
                role="reviewer",
            )


@pytest.mark.asyncio
async def test_approver_approves_and_converts_reservation(
    session_factory, storage_root
) -> None:
    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.clean_text_exact_po(), policy)
        invoice = await InvoiceRepository(session).get(run.invoice_id)
        outcome = await resolve(
            session,
            invoice,
            policy,
            action="approve",
            reason="verified",
            actor="approver",
            role="approver",
        )
        await session.commit()
        assert outcome.status == "approved"
        assert invoice.status == "approved"
        reservations = list(
            (
                await session.execute(
                    select(POReservation).where(POReservation.invoice_id == run.invoice_id)
                )
            ).scalars().all()
        )
        assert reservations and all(r.state == "active" for r in reservations)


@pytest.mark.asyncio
async def test_reject_releases_reservation(session_factory, storage_root) -> None:
    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.clean_text_exact_po(), policy)
        invoice = await InvoiceRepository(session).get(run.invoice_id)
        await resolve(
            session,
            invoice,
            policy,
            action="reject",
            reason="duplicate",
            actor="reviewer",
            role="reviewer",
        )
        await session.commit()
        assert invoice.status == "rejected"
        reservations = list(
            (
                await session.execute(
                    select(POReservation).where(POReservation.invoice_id == run.invoice_id)
                )
            ).scalars().all()
        )
        assert all(r.state == "released" for r in reservations)


@pytest.mark.asyncio
async def test_self_approval_blocked_after_correction(
    session_factory, storage_root
) -> None:
    from app.review.corrections import apply_correction

    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.clean_text_exact_po(), policy)
        invoice = await InvoiceRepository(session).get(run.invoice_id)
        await apply_correction(
            session,
            invoice,
            policy,
            changes={"grand_total": "59000.00"},
            reason="fixing a typo",
            actor="approver",
        )
        await session.commit()
        with pytest.raises(ForbiddenError):
            await resolve(
                session,
                invoice,
                policy,
                action="approve",
                reason="self approve",
                actor="approver",
                role="approver",
            )


@pytest.mark.asyncio
async def test_second_approver_required_for_large_amount(
    session_factory, storage_root
) -> None:
    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        # PO-100000 has total 100000; build an invoice at the threshold.
        # Reuse the split fixture to get a decided invoice on PO-100000.
        run = await run_document(session, fixtures.split_po_invoice(100, 100000), policy)
        invoice = await InvoiceRepository(session).get(run.invoice_id)
        # First approver records a pending approval.
        first = await resolve(
            session,
            invoice,
            policy,
            action="approve",
            reason="first approval",
            actor="approver",
            role="approver",
        )
        await session.commit()
        assert first.requires_second_approver is True
        assert invoice.status == "in_review"

        # Same approver cannot provide the second approval.
        from app.review.errors import ConflictError

        with pytest.raises(ConflictError) as exc_info:
            await resolve(
                session,
                invoice,
                policy,
                action="approve",
                reason="trying twice",
                actor="approver",
                role="approver",
            )
        assert exc_info.value.reason_code == "SECOND_APPROVER_REQUIRED"

        # A second distinct approver completes the approval.
        second = await resolve(
            session,
            invoice,
            policy,
            action="approve",
            reason="second approval",
            actor="approver2",
            role="approver",
        )
        await session.commit()
        assert second.status == "approved"
        assert invoice.status == "approved"


@pytest.mark.asyncio
async def test_request_info_sets_in_review_and_writes_audit(
    session_factory, storage_root
) -> None:
    from app.db.models import ReviewAction
    from app.db.repositories import AuditRepository

    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.clean_text_exact_po(), policy)
        invoice = await InvoiceRepository(session).get(run.invoice_id)
        outcome = await resolve(
            session,
            invoice,
            policy,
            action="request_info",
            reason="need delivery note",
            actor="reviewer",
            role="reviewer",
        )
        await session.commit()
        assert outcome.status == "in_review"
        assert invoice.status == "in_review"
        actions = list(
            (
                await session.execute(
                    select(ReviewAction).where(ReviewAction.invoice_id == run.invoice_id)
                )
            )
            .scalars()
            .all()
        )
        assert any(a.action == "request_info" and a.reason == "need delivery note" for a in actions)
        events = await AuditRepository(session).list_for_invoice(run.invoice_id)
        assert any(e.stage == "resolution" and e.result == "request_info" for e in events)


@pytest.mark.asyncio
async def test_hard_rejection_requires_explicit_approver_override(
    session_factory, storage_root
) -> None:
    from app.db.models import ReviewAction
    from app.db.repositories import AuditRepository
    from app.review.errors import ConflictError, ReviewValidationError
    from tests.support.pdfs import text_pdf

    policy = get_active_policy()
    blocked_pdf = text_pdf(
        [
            "Blocked Components Ltd",
            "Tax Invoice",
            "Invoice No: INV-BLK-1",
            "Invoice Date: 15/11/2026",
            "PO Number: PO-50021",
            "Vendor: Blocked Components Ltd",
            "Currency: INR",
            "GSTIN: 07CCCCC2222C3Z8",
        ],
        totals=["Subtotal: 10,000.00", "Total Tax: 0.00", "Grand Total: 10,000.00"],
    )
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, blocked_pdf, policy)
        assert run.decision == "REJECTED"
        invoice = await InvoiceRepository(session).get(run.invoice_id)

        # Empty reason is rejected.
        with pytest.raises(ReviewValidationError):
            await resolve(
                session,
                invoice,
                policy,
                action="reject",
                reason="  ",
                actor="reviewer",
                role="reviewer",
            )

        # Approving a REJECTED invoice without override=True is blocked.
        with pytest.raises(ConflictError) as exc_info:
            await resolve(
                session,
                invoice,
                policy,
                action="approve",
                reason="trying without override",
                actor="approver",
                role="approver",
                override=False,
            )
        assert exc_info.value.reason_code == "OVERRIDE_REQUIRED"

        # Explicit approver override succeeds and is recorded in review_actions & audit_events.
        outcome = await resolve(
            session,
            invoice,
            policy,
            action="approve",
            reason="executive exception approved",
            actor="approver",
            role="approver",
            override=True,
        )
        await session.commit()
        assert outcome.status == "approved"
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
            a.action == "approve" and a.after_json.get("override") is True
            for a in actions
        )
        events = await AuditRepository(session).list_for_invoice(run.invoice_id)
        assert any(
            e.stage == "resolution" and (e.detail_json or {}).get("override") is True
            for e in events
        )


@pytest.mark.asyncio
async def test_self_approval_blocked_after_select_po(
    session_factory, storage_root
) -> None:
    from app.review.po_selection import select_po

    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.clean_text_exact_po(), policy)
        invoice = await InvoiceRepository(session).get(run.invoice_id)
        await select_po(
            session,
            invoice,
            policy,
            po_number="PO-50021",
            reason="approver selected PO",
            actor="approver",
        )
        await session.commit()
        with pytest.raises(ForbiddenError):
            await resolve(
                session,
                invoice,
                policy,
                action="approve",
                reason="self approve",
                actor="approver",
                role="approver",
            )
