"""T4.6: drop-in PDF upload from the review queue."""

from __future__ import annotations

import pathlib

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.api.main import app
from app.db.models import AuditEvent, Invoice
from app.db.session import get_session
from tests.support.pdfs import text_pdf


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


async def _login(client: AsyncClient) -> None:
    response = await client.post(
        "/login",
        data={"username": "reviewer", "password": "reviewer-token", "next": "/review"},
    )
    assert response.status_code == 303


@pytest.mark.asyncio
async def test_upload_requires_a_session(client: AsyncClient, storage_root) -> None:
    response = await client.post(
        "/review/upload",
        files={"file": ("invoice.pdf", text_pdf(), "application/pdf")},
    )
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")


@pytest.mark.asyncio
async def test_queue_exposes_the_drop_zone(client: AsyncClient, storage_root) -> None:
    await _login(client)
    response = await client.get("/review")
    assert response.status_code == 200
    assert "Drop a PDF invoice here" in response.text
    assert 'action="/review/upload"' in response.text
    assert 'enctype="multipart/form-data"' in response.text
    assert 'type="file"' in response.text
    assert 'accept="application/pdf,.pdf"' in response.text


@pytest.mark.asyncio
async def test_drop_upload_runs_the_pipeline_and_lands_on_review(
    client: AsyncClient, session_factory, storage_root
) -> None:
    await _login(client)
    response = await client.post(
        "/review/upload",
        files={"file": ("invoice.pdf", text_pdf(), "application/pdf")},
    )
    assert response.status_code == 303
    location = response.headers["location"]
    assert location.startswith("/review/")
    invoice_id = location.rsplit("/", 1)[-1]

    async with session_factory() as session:
        invoice = await session.get(Invoice, invoice_id)
        assert invoice is not None
        assert invoice.status == "decided"
        events = list(
            (
                await session.execute(
                    select(AuditEvent)
                    .where(AuditEvent.invoice_id == invoice_id)
                    .order_by(AuditEvent.sequence)
                )
            )
            .scalars()
            .all()
        )
    assert events, "the drop-in upload must write an audit trail"
    assert events[0].stage == "received"
    assert events[0].actor == "reviewer"
    assert events[-1].stage == "decided"

    detail = await client.get(location)
    assert detail.status_code == 200
    assert "Extracted fields" in detail.text
    assert "Audit trail" in detail.text


@pytest.mark.asyncio
async def test_non_pdf_upload_returns_a_plain_error_and_creates_no_invoice(
    client: AsyncClient, session_factory, storage_root
) -> None:
    await _login(client)
    response = await client.post(
        "/review/upload",
        files={"file": ("notes.txt", b"this is not a pdf", "text/plain")},
    )
    assert response.status_code == 303
    location = response.headers["location"]
    assert location.startswith("/review?upload_error=")
    assert "pdf" in location.lower()

    async with session_factory() as session:
        invoices = list((await session.execute(select(Invoice))).scalars().all())
        rejected = list(
            (
                await session.execute(
                    select(AuditEvent).where(AuditEvent.result == "rejected")
                )
            )
            .scalars()
            .all()
        )
    assert invoices == []
    assert len(rejected) == 1

    page = await client.get(location)
    assert page.status_code == 200
    assert "PDF" in page.text


@pytest.mark.asyncio
async def test_empty_upload_is_rejected_cleanly(
    client: AsyncClient, session_factory, storage_root
) -> None:
    await _login(client)
    response = await client.post(
        "/review/upload",
        files={"file": ("empty.pdf", b"", "application/pdf")},
    )
    assert response.status_code == 303
    assert "upload_error=" in response.headers["location"]
    async with session_factory() as session:
        assert list((await session.execute(select(Invoice))).scalars().all()) == []
