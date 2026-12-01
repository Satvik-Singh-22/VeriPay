"""T3.1 review data endpoints."""

from __future__ import annotations

import pathlib

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.main import app
from app.db.session import get_session
from app.policy.loader import get_active_policy
from tests.support import fixtures
from tests.support.pipeline import load_reference, run_document


async def _ready_invoice(session_factory, storage_root) -> str:
    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.clean_text_exact_po(), policy)
        await session.commit()
        return run.invoice_id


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
async def storage_root(tmp_path: pathlib.Path, monkeypatch) -> pathlib.Path:
    root = tmp_path / "storage"
    monkeypatch.setattr("app.storage.settings.storage_dir", str(root))
    return root


@pytest.mark.asyncio
async def test_unauthenticated_get_invoice_is_rejected(
    client: AsyncClient, session_factory, storage_root
) -> None:
    invoice_id = await _ready_invoice(session_factory, storage_root)
    response = await client.get(f"/invoices/{invoice_id}")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_get_invoice_returns_all_sections(
    client: AsyncClient, session_factory, storage_root
) -> None:
    invoice_id = await _ready_invoice(session_factory, storage_root)
    response = await client.get(
        f"/invoices/{invoice_id}", headers={"Authorization": "Bearer reviewer-token"}
    )
    assert response.status_code == 200
    body = response.json()
    for section in (
        "invoice",
        "extraction",
        "fields",
        "lines",
        "vendor",
        "po_candidates",
        "financial",
        "duplicates",
        "validation",
        "decision",
        "review_actions",
    ):
        assert section in body, section
    assert body["decision"]["decision"] == "APPROVED"
    assert body["po_candidates"], "po candidates missing"


@pytest.mark.asyncio
async def test_get_invoice_file_streams_pdf(
    client: AsyncClient, session_factory, storage_root
) -> None:
    invoice_id = await _ready_invoice(session_factory, storage_root)
    response = await client.get(
        f"/invoices/{invoice_id}/file",
        headers={"Authorization": "Bearer reviewer-token"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/pdf")


@pytest.mark.asyncio
async def test_get_unknown_invoice_returns_404(
    client: AsyncClient, session_factory, storage_root
) -> None:
    response = await client.get(
        "/invoices/does-not-exist", headers={"Authorization": "Bearer reviewer-token"}
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_get_invoice_file_requires_auth(
    client: AsyncClient, session_factory, storage_root
) -> None:
    invoice_id = await _ready_invoice(session_factory, storage_root)
    response = await client.get(f"/invoices/{invoice_id}/file")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_scanned_invoice_flags_low_confidence_and_missing_fields(
    client: AsyncClient, session_factory, storage_root
) -> None:
    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.scanned_partly_unreadable(), policy)
        await session.commit()
        invoice_id = run.invoice_id

    response = await client.get(
        f"/invoices/{invoice_id}",
        headers={"Authorization": "Bearer reviewer-token"},
    )
    assert response.status_code == 200
    body = response.json()
    flags = {f["path"]: f["flag"] for f in body["fields"]}
    values = {f["path"]: f["value"] for f in body["fields"]}
    assert values["grand_total"] is None
    assert flags["grand_total"] in {"low", "missing"}
    assert any(flag == "low" for flag in flags.values())
    assert body["decision"]["decision"] == "NEEDS_REVIEW"
    assert body["decision"]["explanation"]


@pytest.mark.asyncio
async def test_api_correction_select_po_and_resolution_roundtrip(
    client: AsyncClient, session_factory, storage_root
) -> None:
    invoice_id = await _ready_invoice(session_factory, storage_root)

    # Unauthenticated POSTs are rejected.
    unauth = await client.post(
        f"/invoices/{invoice_id}/resolution",
        json={"action": "approve", "reason": "ok"},
    )
    assert unauth.status_code == 401

    # Reviewer cannot approve via API.
    forbidden = await client.post(
        f"/invoices/{invoice_id}/resolution",
        headers={"Authorization": "Bearer reviewer-token"},
        json={"action": "approve", "reason": "ok"},
    )
    assert forbidden.status_code == 403

    # Reviewer can correct and select PO.
    corrected = await client.post(
        f"/invoices/{invoice_id}/corrections",
        headers={"Authorization": "Bearer reviewer-token"},
        json={"changes": {"invoice_number": "INV-1042-A"}, "reason": "clarified number"},
    )
    assert corrected.status_code == 200
    assert corrected.json()["extraction"]["source"] == "human_correction"

    selected = await client.post(
        f"/invoices/{invoice_id}/select-po",
        headers={"Authorization": "Bearer reviewer-token"},
        json={"po_number": "PO-50021", "reason": "confirmed PO"},
    )
    assert selected.status_code == 200
    assert selected.json()["financial"]["selection_basis"] == "human"

    # Approver (distinct from reviewer) can approve.
    approved = await client.post(
        f"/invoices/{invoice_id}/resolution",
        headers={"Authorization": "Bearer approver-token"},
        json={"action": "approve", "reason": "verified"},
    )
    assert approved.status_code == 200
    assert approved.json()["resolution"]["status"] == "approved"
