"""T3.4 reviewer screen end to end."""

from __future__ import annotations

import pathlib

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.main import app
from app.db.session import get_session
from app.policy.loader import get_active_policy
from tests.support import fixtures
from tests.support.pipeline import load_reference, run_document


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


async def _ready_invoice(session_factory) -> str:
    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        run = await run_document(session, fixtures.scanned_partly_unreadable(), policy)
        await session.commit()
        return run.invoice_id


@pytest.mark.asyncio
async def test_login_and_queue_render(client: AsyncClient, session_factory, storage_root) -> None:
    invoice_id = await _ready_invoice(session_factory)
    # unauthenticated redirect
    response = await client.get("/review")
    assert response.status_code in (303, 307)
    # login
    response = await client.post(
        "/login", data={"username": "reviewer", "password": "reviewer-token", "next": "/review"}
    )
    assert response.status_code == 303
    # queue renders
    response = await client.get("/review")
    assert response.status_code == 200
    assert invoice_id[:8] in response.text


@pytest.mark.asyncio
async def test_review_detail_renders_pdf_and_fields(
    client: AsyncClient, session_factory, storage_root
) -> None:
    invoice_id = await _ready_invoice(session_factory)
    await client.post(
        "/login", data={"username": "reviewer", "password": "reviewer-token", "next": "/review"}
    )
    response = await client.get(f"/review/{invoice_id}")
    assert response.status_code == 200
    assert "Original document" in response.text
    assert "Extracted fields" in response.text
    assert "Line items" in response.text
    assert "Financial analysis" in response.text
    assert "PO candidates" in response.text
    assert "Resolution" in response.text
    assert f'action="/review/{invoice_id}/corrections"' in response.text
    assert f'action="/review/{invoice_id}/select-po"' in response.text
    assert f'action="/review/{invoice_id}/resolution"' in response.text
    assert "flag-missing" in response.text or "flag-low" in response.text


@pytest.mark.asyncio
async def test_review_page_shows_pipeline_rail_and_role_gating(
    client: AsyncClient, session_factory, storage_root
) -> None:
    invoice_id = await _ready_invoice(session_factory)

    await client.post(
        "/login", data={"username": "reviewer", "password": "reviewer-token", "next": "/review"}
    )
    reviewer_html = (await client.get(f"/review/{invoice_id}")).text
    assert "data-stage-rail" in reviewer_html
    assert reviewer_html.count('data-stage-state="done"') == 7
    assert 'data-can-approve="false"' in reviewer_html
    assert "Only an approver can approve" in reviewer_html

    await client.post(
        "/login", data={"username": "approver", "password": "approver-token", "next": "/review"}
    )
    approver_html = (await client.get(f"/review/{invoice_id}")).text
    assert 'data-can-approve="true"' in approver_html
    assert "Only an approver can approve" not in approver_html


@pytest.mark.asyncio
async def test_edge_case_1_scanned_invoice_resolved_end_to_end_via_ui(
    client: AsyncClient, session_factory, storage_root
) -> None:
    invoice_id = await _ready_invoice(session_factory)

    # Reviewer logs in, corrects the distorted invoice number & missing grand total,
    # and selects PO-50021 via the UI form routes.
    await client.post(
        "/login", data={"username": "reviewer", "password": "reviewer-token", "next": "/review"}
    )
    corr = await client.post(
        f"/review/{invoice_id}/corrections",
        data={
            "changes": '{"invoice_number": "INV-1042", "grand_total": "59000.00"}',
            "reason": "read distorted scan fields",
        },
    )
    assert corr.status_code == 303
    assert "error=" not in corr.headers["location"]

    po_sel = await client.post(
        f"/review/{invoice_id}/select-po",
        data={"po_number": "PO-50021", "reason": "matched to open office chairs PO"},
    )
    assert po_sel.status_code == 303
    assert "error=" not in po_sel.headers["location"]

    # Approver logs in and approves via the UI resolution form.
    await client.post(
        "/login", data={"username": "approver", "password": "approver-token", "next": "/review"}
    )
    res = await client.post(
        f"/review/{invoice_id}/resolution",
        data={"action": "approve", "reason": "verified against scan"},
    )
    assert res.status_code == 303
    assert "error=" not in res.headers["location"]

    detail = await client.get(f"/review/{invoice_id}")
    assert detail.status_code == 200
    assert "approved" in detail.text
    assert "Review history" in detail.text
    assert "verified against scan" in detail.text


@pytest.mark.asyncio
async def test_edge_case_3_duplicate_resolved_end_to_end_via_ui(
    client: AsyncClient, session_factory, storage_root
) -> None:
    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        await run_document(session, fixtures.clean_text_exact_po(), policy)
        dup_run = await run_document(session, fixtures.duplicate_rescan(), policy)
        await session.commit()
        dup_id = dup_run.invoice_id

    await client.post(
        "/login", data={"username": "reviewer", "password": "reviewer-token", "next": "/review"}
    )
    detail = await client.get(f"/review/{dup_id}")
    assert detail.status_code == 200
    assert "Duplicates" in detail.text

    res = await client.post(
        f"/review/{dup_id}/resolution",
        data={"action": "reject", "reason": "duplicate of INV-1042"},
    )
    assert res.status_code == 303
    assert "error=" not in res.headers["location"]

    after = await client.get(f"/review/{dup_id}")
    assert after.status_code == 200
    assert "rejected" in after.text
    assert "duplicate of INV-1042" in after.text
