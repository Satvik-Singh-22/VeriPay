"""T1.1: upload endpoint and file intake."""

from __future__ import annotations

import hashlib
import pathlib

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.api.main import app, policy_dependency
from app.db.models import Invoice
from app.db.session import get_session
from app.policy.schema import Policy
from app.storage import sha256_bytes
from tests.support.pdfs import corrupt_pdf, encrypted_pdf, text_pdf


@pytest.fixture
async def client(session_factory) -> AsyncClient:
    """Async httpx client wired to the overridden database session."""

    async def override_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    app.dependency_overrides.pop(get_session, None)


@pytest.fixture
async def storage_dir(tmp_path: pathlib.Path, monkeypatch) -> pathlib.Path:
    root = tmp_path / "var"
    monkeypatch.setattr("app.storage.settings.storage_dir", str(root))
    return root


HEADERS = {"Authorization": "Bearer reviewer-token"}


async def _upload(client: AsyncClient, data: bytes, filename: str = "invoice.pdf"):
    return await client.post(
        "/invoices",
        files={"file": (filename, data, "application/pdf")},
        headers=HEADERS,
    )


@pytest.mark.asyncio
async def test_valid_upload_is_accepted(client: AsyncClient) -> None:
    pdf_bytes = text_pdf()
    response = await _upload(client, pdf_bytes)
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "received"
    assert body["sha256"] == hashlib.sha256(pdf_bytes).hexdigest()


@pytest.mark.asyncio
async def test_non_pdf_upload_is_rejected(client: AsyncClient) -> None:
    response = await _upload(client, b"not a pdf at all", filename="invoice.txt")
    assert response.status_code == 415
    assert response.json()["detail"]["reason_code"] == "INPUT_UNREADABLE_FILE"


@pytest.mark.asyncio
async def test_corrupt_pdf_upload_is_rejected_and_original_preserved(
    client: AsyncClient,
    session_factory,
    storage_dir: pathlib.Path,
) -> None:
    data = corrupt_pdf()
    response = await _upload(client, data)
    assert response.status_code == 415
    assert response.json()["detail"]["reason_code"] == "INPUT_UNREADABLE_FILE"

    async with session_factory() as session:
        assert (await session.execute(select(Invoice))).scalars().all() == []

    stored = storage_dir / "rejected" / f"{sha256_bytes(data)}.pdf"
    assert stored.exists()
    assert stored.read_bytes() == data


@pytest.mark.asyncio
async def test_encrypted_pdf_upload_is_rejected_and_original_preserved(
    client: AsyncClient,
    session_factory,
    storage_dir: pathlib.Path,
) -> None:
    data = encrypted_pdf()
    response = await _upload(client, data)
    assert response.status_code == 415
    assert response.json()["detail"]["reason_code"] == "INPUT_UNREADABLE_FILE"

    async with session_factory() as session:
        assert (await session.execute(select(Invoice))).scalars().all() == []

    stored = storage_dir / "rejected" / f"{sha256_bytes(data)}.pdf"
    assert stored.exists()
    assert stored.read_bytes() == data


@pytest.mark.asyncio
async def test_oversized_upload_is_rejected(client: AsyncClient, tmp_path: pathlib.Path) -> None:

    policy: Policy = policy_dependency()
    small_policy = policy.model_copy(
        update={"intake": policy.intake.model_copy(update={"max_file_mb": 1})}
    )
    app.dependency_overrides[policy_dependency] = lambda: small_policy  # type: ignore[misc]
    try:
        data = b"%PDF-1.4\n" + b"0" * (1 * 1024 * 1024)
        response = await _upload(client, data)
    finally:
        app.dependency_overrides.pop(policy_dependency, None)

    assert response.status_code == 413
    assert response.json()["detail"]["reason_code"] == "INPUT_UNREADABLE_FILE"


@pytest.mark.asyncio
async def test_audit_endpoint_returns_received_event(client: AsyncClient) -> None:
    upload = await _upload(client, text_pdf())
    assert upload.status_code == 202
    invoice_id = upload.json()["invoice_id"]

    audit = await client.get(f"/invoices/{invoice_id}/audit", headers=HEADERS)
    assert audit.status_code == 200
    body = audit.json()
    assert body["invoice_id"] == invoice_id
    assert len(body["events"]) == 1
    assert body["events"][0]["stage"] == "received"
    assert body["events"][0]["result"] == "accepted"
    assert body["events"][0]["sequence"] == 1
