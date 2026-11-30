"""T1.2: pipeline runner over the database job queue."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.pipeline.runner as runner_module
from app.contracts.invoice import CanonicalInvoice
from app.db.models import AuditEvent, Extraction, Invoice, PipelineJob
from app.pipeline.intake import receive_invoice
from app.pipeline.runner import run_invoice
from app.pipeline.stages import StageError
from app.policy.loader import get_active_policy
from tests.support.pdfs import scanned_pdf, text_pdf


async def test_full_pipeline_runs_to_normalised(session_factory) -> None:
    """A clean invoice flows through typed -> text_extracted -> fields_extracted -> normalised."""
    async with session_factory() as session:
        result = await receive_invoice(session, text_pdf(), get_active_policy())
        assert result.status == "received"

        outcomes = await run_invoice(session, result.invoice_id, get_active_policy())
        stages = [outcome.stage for outcome in outcomes]
        assert stages == [
            "typed",
            "text_extracted",
            "fields_extracted",
            "normalised",
            "evidence_gathered",
            "decided",
        ]

        invoice = (
            await session.execute(select(Invoice).where(Invoice.invoice_id == result.invoice_id))
        ).scalar_one()
        assert invoice.status == "decided"


async def test_rerunning_completed_stages_is_idempotent(session_factory) -> None:
    """A second run of a finished invoice creates no new rows and does no work."""
    async with session_factory() as session:
        result = await receive_invoice(session, text_pdf(), get_active_policy())
        await run_invoice(session, result.invoice_id, get_active_policy())

        from app.db.models import Extraction

        extractions = (
            (
                await session.execute(
                    select(Extraction).where(Extraction.invoice_id == result.invoice_id)
                )
            )
            .scalars()
            .all()
        )
        jobs = (
            (
                await session.execute(
                    select(PipelineJob).where(PipelineJob.invoice_id == result.invoice_id)
                )
            )
            .scalars()
            .all()
        )

        assert len(extractions) == 1
        assert all(job.status == "done" for job in jobs)

        outcomes = await run_invoice(session, result.invoice_id, get_active_policy())
        assert outcomes == []


async def test_failed_stage_is_resumed_and_audited(session_factory) -> None:
    """A failing stage writes an audit event, then a resume completes the run."""
    original = runner_module.run_stage
    failures = {"count": 0}

    async def failing(
        session: AsyncSession,
        invoice,
        stage: str,
        policy,
        *,
        ocr_engine=None,
    ):
        if stage == "text_extracted" and failures["count"] == 0:
            failures["count"] += 1
            raise StageError("text_extracted", "simulated OCR failure")
        return await original(session, invoice, stage, policy, ocr_engine=ocr_engine)

    runner_module.run_stage = failing
    try:
        async with session_factory() as session:
            result = await receive_invoice(session, text_pdf(), get_active_policy())
            outcomes = await run_invoice(session, result.invoice_id, get_active_policy())
            assert outcomes[-1].status == "failed"

            events = (
                (
                    await session.execute(
                        select(AuditEvent).where(AuditEvent.invoice_id == result.invoice_id)
                    )
                )
                .scalars()
                .all()
            )
            assert events[-1].stage == "text_extracted"
            assert events[-1].result == "failed"

            resumed = await run_invoice(session, result.invoice_id, get_active_policy())
            assert resumed[-1].status == "done"
    finally:
        runner_module.run_stage = original


async def test_scanned_fixture_flows_through_the_pipeline(session_factory) -> None:
    """A scanned invoice uploads, gets OCR text, extracts and normalises."""
    from app.pipeline.intake import receive_invoice

    async with session_factory() as session:
        result = await receive_invoice(session, scanned_pdf(), get_active_policy())
        await run_invoice(session, result.invoice_id, get_active_policy(), ocr_engine=None)

        invoice = (
            await session.execute(select(Invoice).where(Invoice.invoice_id == result.invoice_id))
        ).scalar_one()
        assert invoice.status == "decided"

        extractions = (
            (
                await session.execute(
                    select(Extraction).where(Extraction.invoice_id == result.invoice_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(extractions) == 1
        canonical = CanonicalInvoice.model_validate(extractions[0].canonical_json)
        assert canonical is not None


async def test_full_audit_trail_is_ordered(session_factory) -> None:
    """The full intake-to-normalised run writes one ordered audit event per stage."""
    from app.db.repositories import AuditRepository

    async with session_factory() as session:
        result = await receive_invoice(session, text_pdf(), get_active_policy())
        await run_invoice(session, result.invoice_id, get_active_policy())

        audit = AuditRepository(session)
        events = await audit.list_for_invoice(result.invoice_id)
        assert [event.stage for event in events] == [
            "received",
            "typed",
            "text_extracted",
            "fields_extracted",
            "normalised",
            "evidence_gathered",
            "decided",
        ]
        assert [event.sequence for event in events] == [1, 2, 3, 4, 5, 6, 7]
        assert events[0].result == "accepted"
        assert all(event.result == "ok" for event in events[1:-1])
        assert events[-1].result in ("APPROVED", "NEEDS_REVIEW", "REJECTED")
