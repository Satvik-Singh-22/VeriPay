"""T4.1: Result page, audit viewer, and filtered invoice list."""

from __future__ import annotations

import pathlib

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.main import app
from app.db.session import get_session
from app.policy.loader import get_active_policy
from tests.support import fixtures
from tests.support.pdfs import text_pdf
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


def _blocked_vendor_pdf() -> bytes:
    return text_pdf(
        [
            "Blocked Components Ltd",
            "Tax Invoice",
            "Invoice No: INV-BLK-1",
            "Invoice Date: 15/11/2026",
            "PO Number: PO-CANCELLED",
            "Vendor: Blocked Components Ltd",
            "Currency: INR",
            "GSTIN: 07CCCCC2222C3Z8",
        ],
        table_rows=[("Resistor", "10", "NOS", "100.00", "18%", "180.00", "1180.00")],
        totals=["Subtotal: 1,000.00", "Total Tax: 180.00", "Grand Total: 1,180.00"],
    )


async def _seed_three_decisions(session_factory) -> dict[str, str]:
    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        approved = await run_document(session, fixtures.clean_text_exact_po(), policy)
        needs_review = await run_document(session, fixtures.scanned_partly_unreadable(), policy)
        rejected = await run_document(session, _blocked_vendor_pdf(), policy)
        await session.commit()
        return {
            "APPROVED": approved.invoice_id,
            "NEEDS_REVIEW": needs_review.invoice_id,
            "REJECTED": rejected.invoice_id,
        }


@pytest.mark.asyncio
async def test_list_invoices_requires_auth_and_filters(
    client: AsyncClient, session_factory, storage_root
) -> None:
    ids = await _seed_three_decisions(session_factory)

    unauth = await client.get("/invoices")
    assert unauth.status_code == 401

    headers = {"Authorization": "Bearer reviewer-token"}
    all_resp = await client.get("/invoices", headers=headers)
    assert all_resp.status_code == 200
    body = all_resp.json()
    assert body["total"] == 3
    assert len(body["items"]) == 3

    only_rejected = await client.get(
        "/invoices", params={"decision": "REJECTED"}, headers=headers
    )
    assert only_rejected.status_code == 200
    rej_items = only_rejected.json()["items"]
    assert len(rej_items) == 1
    assert rej_items[0]["invoice_id"] == ids["REJECTED"]
    assert rej_items[0]["decision"] == "REJECTED"

    by_vendor = await client.get(
        "/invoices", params={"vendor": "Blocked"}, headers=headers
    )
    assert by_vendor.status_code == 200
    assert [i["invoice_id"] for i in by_vendor.json()["items"]] == [ids["REJECTED"]]


@pytest.mark.asyncio
async def test_list_reports_counts_and_supports_search(
    client: AsyncClient, session_factory, storage_root
) -> None:
    ids = await _seed_three_decisions(session_factory)
    headers = {"Authorization": "Bearer reviewer-token"}

    body = (await client.get("/invoices", headers=headers)).json()
    assert body["counts"] == {
        "approved": 1,
        "needs_review": 1,
        "rejected": 1,
        "undecided": 0,
    }

    by_number = await client.get("/invoices", params={"q": "INV-BLK-1"}, headers=headers)
    assert [i["invoice_id"] for i in by_number.json()["items"]] == [ids["REJECTED"]]

    by_vendor = await client.get("/invoices", params={"q": "blocked"}, headers=headers)
    assert [i["invoice_id"] for i in by_vendor.json()["items"]] == [ids["REJECTED"]]

    no_match = await client.get("/invoices", params={"q": "nothing-here"}, headers=headers)
    assert no_match.json()["items"] == []
    assert no_match.json()["counts"]["approved"] == 0


@pytest.mark.asyncio
async def test_get_invoice_payload_includes_audit_and_three_way_not_implemented(
    client: AsyncClient, session_factory, storage_root
) -> None:
    ids = await _seed_three_decisions(session_factory)
    headers = {"Authorization": "Bearer reviewer-token"}

    resp = await client.get(f"/invoices/{ids['APPROVED']}", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["file_url"] == f"/invoices/{ids['APPROVED']}/file"
    assert data["three_way_matching"]["status"] == "not_implemented"
    assert len(data["audit_events"]) >= 6
    stages = [e["stage"] for e in data["audit_events"]]
    assert "received" in stages
    assert "decided" in stages


@pytest.mark.asyncio
@pytest.mark.parametrize("decision_key", ["APPROVED", "NEEDS_REVIEW", "REJECTED"])
async def test_result_page_renders_all_required_sections_for_each_outcome(
    decision_key: str, client: AsyncClient, session_factory, storage_root
) -> None:
    ids = await _seed_three_decisions(session_factory)
    invoice_id = ids[decision_key]

    await client.post(
        "/login", data={"username": "reviewer", "password": "reviewer-token", "next": "/review"}
    )

    for path in (f"/review/{invoice_id}", f"/invoices/{invoice_id}/result"):
        resp = await client.get(path)
        assert resp.status_code == 200
        html = resp.text
        assert f"/invoices/{invoice_id}/file" in html
        assert "Extracted fields" in html
        assert "Line items" in html
        assert "PO matching" in html or "PO candidates" in html
        assert "Vendor" in html
        assert "Financial analysis" in html
        assert "Duplicates" in html
        assert "Validation" in html
        assert "Audit trail" in html
        assert "not implemented" in html.lower()
        assert decision_key in html


@pytest.mark.asyncio
async def test_queue_dashboard_supports_filters(
    client: AsyncClient, session_factory, storage_root
) -> None:
    ids = await _seed_three_decisions(session_factory)
    await client.post(
        "/login", data={"username": "reviewer", "password": "reviewer-token", "next": "/review"}
    )

    resp = await client.get("/review", params={"decision": "APPROVED"})
    assert resp.status_code == 200
    assert ids["APPROVED"][:8] in resp.text
    assert ids["REJECTED"][:8] not in resp.text
