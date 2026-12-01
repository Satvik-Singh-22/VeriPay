"""T4.2: fault injection and recovery at every pipeline stage.

Each stage is failed once with an exception that deliberately contains invoice
content. The runner must keep the original PDF untouched, persist a
stage-specific error code whose summary contains no invoice content, write a
failed audit event, and allow a reprocess from the failed stage to complete.
"""

from __future__ import annotations

import pathlib

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.pipeline.runner as runner_module
from app.db.models import AuditEvent, Invoice, PipelineJob
from app.pipeline.intake import receive_invoice
from app.pipeline.runner import reprocess_from_stage, run_invoice
from app.pipeline.stages import STAGES
from app.policy.loader import get_active_policy
from tests.support.pdfs import text_pdf

# A leaked message an unscrubbed implementation might persist or log.
LEAK = "ABC Supplies Pvt Ltd GSTIN 27AAAAA0000A1Z2 grand total 59000.00"

EXPECTED_CODES = {
    "typed": "INTAKE_FAILED",
    "text_extracted": "OCR_FAILED",
    "fields_extracted": "EXTRACTION_FAILED",
    "normalised": "NORMALISATION_FAILED",
    "evidence_gathered": "EVIDENCE_FAILED",
    "decided": "DECISION_FAILED",
}


@pytest.fixture
def storage_root(tmp_path: pathlib.Path, monkeypatch) -> pathlib.Path:
    root = tmp_path / "storage"
    monkeypatch.setattr("app.storage.settings.storage_dir", str(root))
    return root


@pytest.mark.parametrize("stage", STAGES)
async def test_stage_failure_is_recoverable_and_leaks_nothing(
    stage: str, session_factory, storage_root: pathlib.Path
) -> None:
    original = runner_module.run_stage
    failed_once = {"done": False}

    async def failing(
        session: AsyncSession,
        invoice,
        current_stage: str,
        policy,
        *,
        ocr_engine=None,
    ):
        if current_stage == stage and not failed_once["done"]:
            failed_once["done"] = True
            raise RuntimeError(LEAK)
        return await original(session, invoice, current_stage, policy, ocr_engine=ocr_engine)

    data = text_pdf()
    runner_module.run_stage = failing
    try:
        async with session_factory() as session:
            intake = await receive_invoice(session, data, get_active_policy())
            outcomes = await run_invoice(session, intake.invoice_id, get_active_policy())
            assert outcomes[-1].status == "failed"

            job = next(
                job
                for job in (
                    await session.execute(
                        select(PipelineJob).where(PipelineJob.invoice_id == intake.invoice_id)
                    )
                )
                .scalars()
                .all()
                if job.stage == stage
            )
            assert job.status == "failed"
            assert job.last_error is not None
            assert job.last_error.startswith(EXPECTED_CODES[stage] + ":")
            assert "RuntimeError" in job.last_error
            assert LEAK not in job.last_error
            assert "ABC Supplies" not in job.last_error
            assert "59000" not in job.last_error

            events = (
                (
                    await session.execute(
                        select(AuditEvent).where(AuditEvent.invoice_id == intake.invoice_id)
                    )
                )
                .scalars()
                .all()
            )
            failure = events[-1]
            assert failure.stage == stage
            assert failure.result == "failed"
            assert failure.detail_json["reason_code"] == EXPECTED_CODES[stage]
            assert "ABC Supplies" not in str(failure.detail_json)
            assert "59000" not in str(failure.detail_json)

            invoice = (
                await session.execute(
                    select(Invoice).where(Invoice.invoice_id == intake.invoice_id)
                )
            ).scalar_one()
            # The original bytes are preserved unmodified.
            assert pathlib.Path(invoice.file_path).read_bytes() == data
    finally:
        runner_module.run_stage = original

    # The failure is now cleared: reprocessing the failed stage completes.
    async with session_factory() as session:
        invoice = (
            await session.execute(select(Invoice).order_by(Invoice.received_at.desc()).limit(1))
        ).scalar_one()
        from_stage = await reprocess_from_stage(
            session, invoice.invoice_id, "failed", actor="reviewer"
        )
        assert from_stage == stage
        outcomes = await run_invoice(session, invoice.invoice_id, get_active_policy())
        assert outcomes
        assert outcomes[-1].status == "done"
        await session.commit()

        refreshed = (
            await session.execute(select(Invoice).where(Invoice.invoice_id == invoice.invoice_id))
        ).scalar_one()
        assert refreshed.status == "decided"

        requested = (
            (
                await session.execute(
                    select(AuditEvent).where(
                        AuditEvent.invoice_id == invoice.invoice_id,
                        AuditEvent.stage == "reprocess_requested",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(requested) == 1
        assert requested[0].detail_json["from_stage"] == stage
        assert requested[0].actor == "reviewer"

        jobs = (
            (
                await session.execute(
                    select(PipelineJob).where(PipelineJob.invoice_id == invoice.invoice_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(jobs) == len(STAGES)
        assert all(job.status == "done" for job in jobs)


async def test_reprocess_rejects_unknown_stage(session_factory, storage_root) -> None:
    async with session_factory() as session:
        intake = await receive_invoice(session, text_pdf(), get_active_policy())
        await run_invoice(session, intake.invoice_id, get_active_policy())
        with pytest.raises(ValueError):
            await reprocess_from_stage(session, intake.invoice_id, "not-a-stage", actor="reviewer")


async def test_reprocess_requires_a_known_invoice(session_factory, storage_root) -> None:
    async with session_factory() as session:
        with pytest.raises(ValueError):
            await reprocess_from_stage(session, "missing-invoice", "failed", actor="reviewer")
