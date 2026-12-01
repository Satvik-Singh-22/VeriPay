"""T4.2: the reprocess endpoint retries a failed pipeline stage."""

from __future__ import annotations

import pathlib

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

import app.pipeline.runner as runner_module
from app.api.main import app
from app.db.models import Invoice, PipelineJob
from app.db.session import get_session
from app.pipeline.runner import run_invoice
from app.policy.loader import get_active_policy
from tests.support.pdfs import text_pdf

HEADERS = {"Authorization": "Bearer reviewer-token"}


@pytest.fixture
async def client(session_factory) -> AsyncClient:
    async def override_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    app.dependency_overrides.pop(get_session, None)


@pytest.fixture
def storage_root(tmp_path: pathlib.Path, monkeypatch) -> pathlib.Path:
    root = tmp_path / "storage"
    monkeypatch.setattr("app.storage.settings.storage_dir", str(root))
    return root


async def test_reprocess_endpoint_resumes_from_the_failed_stage(
    client: AsyncClient, session_factory, storage_root
) -> None:
    original = runner_module.run_stage
    failed_once = {"done": False}

    async def failing(session, invoice, stage, policy, *, ocr_engine=None):
        if stage == "normalised" and not failed_once["done"]:
            failed_once["done"] = True
            raise RuntimeError("simulated normalisation failure")
        return await original(session, invoice, stage, policy, ocr_engine=ocr_engine)

    upload = await client.post(
        "/invoices",
        files={"file": ("invoice.pdf", text_pdf(), "application/pdf")},
        headers=HEADERS,
    )
    assert upload.status_code == 202
    invoice_id = upload.json()["invoice_id"]

    runner_module.run_stage = failing
    try:
        async with session_factory() as session:
            await run_invoice(session, invoice_id, get_active_policy())
            job = (
                await session.execute(
                    select(PipelineJob).where(
                        PipelineJob.invoice_id == invoice_id,
                        PipelineJob.stage == "normalised",
                    )
                )
            ).scalar_one()
            assert job.status == "failed"
            assert job.last_error is not None
            assert job.last_error.startswith("NORMALISATION_FAILED: RuntimeError")
    finally:
        runner_module.run_stage = original

    response = await client.post(
        f"/invoices/{invoice_id}/reprocess", json={"stage": "failed"}, headers=HEADERS
    )
    assert response.status_code == 200
    body = response.json()
    assert body["reprocess"]["from_stage"] == "normalised"
    assert body["reprocess"]["outcomes"][-1]["status"] == "done"
    assert body["decision"]["decision"] in {"APPROVED", "NEEDS_REVIEW", "REJECTED"}
    assert body["processing_error"] is None

    async with session_factory() as session:
        invoice = (
            await session.execute(select(Invoice).where(Invoice.invoice_id == invoice_id))
        ).scalar_one()
        assert invoice.status == "decided"
        jobs = (
            (
                await session.execute(
                    select(PipelineJob).where(PipelineJob.invoice_id == invoice_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(jobs) == 6
        assert all(job.status == "done" for job in jobs)


async def test_reprocess_endpoint_rejects_unknown_stage(
    client: AsyncClient, session_factory, storage_root
) -> None:
    upload = await client.post(
        "/invoices",
        files={"file": ("invoice.pdf", text_pdf(), "application/pdf")},
        headers=HEADERS,
    )
    invoice_id = upload.json()["invoice_id"]

    response = await client.post(
        f"/invoices/{invoice_id}/reprocess", json={"stage": "bogus"}, headers=HEADERS
    )
    assert response.status_code == 400
    assert response.json()["detail"]["reason_code"] == "REPROCESS_INVALID_STAGE"
