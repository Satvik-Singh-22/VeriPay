"""T4.3: authentication, signed sessions, headers, log scrubbing and retention."""

from __future__ import annotations

import logging
import pathlib
import stat

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.main import app
from app.auth import (
    SESSION_COOKIE,
    Principal,
    sign_session_cookie,
    verify_session_cookie,
)
from app.db.session import get_session, settings
from app.logging import LogScrubbingFilter, log_pipeline_event
from app.policy.loader import get_active_policy
from app.storage import read_bytes, store_original
from tests.support import fixtures
from tests.support.pdfs import encrypted_pdf, text_pdf
from tests.support.pipeline import load_reference, run_document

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


@pytest.mark.parametrize(
    "method,path",
    [
        ("post", "/invoices"),
        ("get", "/invoices"),
        ("get", "/invoices/some-id/audit"),
        ("post", "/invoices/some-id/reprocess"),
    ],
)
async def test_sensitive_endpoints_require_authentication(
    method: str, path: str, client: AsyncClient
) -> None:
    if method == "post" and path == "/invoices":
        response = await client.post(
            path, files={"file": ("invoice.pdf", text_pdf(), "application/pdf")}
        )
    elif method == "post":
        response = await client.post(path, json={"stage": "failed"})
    else:
        response = await client.get(path)
    assert response.status_code == 401


async def test_upload_and_audit_accept_a_bearer_token(client: AsyncClient) -> None:
    upload = await client.post(
        "/invoices",
        files={"file": ("invoice.pdf", text_pdf(), "application/pdf")},
        headers=HEADERS,
    )
    assert upload.status_code == 202
    invoice_id = upload.json()["invoice_id"]

    audit = await client.get(f"/invoices/{invoice_id}/audit", headers=HEADERS)
    assert audit.status_code == 200


def test_signed_session_cookie_round_trip_and_tampering() -> None:
    principal = Principal(user_id="reviewer", role="reviewer")
    cookie = sign_session_cookie(principal)
    restored = verify_session_cookie(cookie)
    assert restored is not None
    assert restored.user_id == "reviewer"
    assert restored.role == "reviewer"

    body, signature = cookie.rsplit(".", 1)
    tampered = f"{body}.{'0' * len(signature)}"
    assert verify_session_cookie(tampered) is None

    with pytest.raises(ValueError):
        Principal(user_id="reviewer", role="administrator")
        sign_session_cookie(Principal(user_id="reviewer", role="administrator"))


def test_expired_session_cookie_is_rejected() -> None:
    principal = Principal(user_id="reviewer", role="reviewer")
    cookie = sign_session_cookie(principal, ttl_seconds=-1)
    assert verify_session_cookie(cookie) is None


async def test_login_sets_a_signed_cookie_that_is_accepted(client: AsyncClient) -> None:
    response = await client.post(
        "/login",
        data={"username": "reviewer", "password": "reviewer-token", "next": "/review"},
    )
    assert response.status_code == 303

    raw = client.cookies.get(SESSION_COOKIE)
    assert raw is not None
    assert verify_session_cookie(raw) is not None

    # A tampered cookie cannot authenticate.
    client.cookies.set(SESSION_COOKIE, "not-a-valid-session")
    assert (await client.get("/review")).status_code in (303, 307)


async def test_security_headers_are_present(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "SAMEORIGIN"
    assert response.headers["referrer-policy"] == "no-referrer"


def test_log_scrubbing_redacts_keys_patterns_and_ids(caplog) -> None:
    caplog.handler.addFilter(LogScrubbingFilter())
    logger = logging.getLogger("veripay.test.scrub")
    caplog.set_level(logging.DEBUG, logger="veripay.test.scrub")

    logger.info(
        "invoice %s vendor %s amount %s",
        "INV-1042",
        "ABC Supplies Pvt Ltd",
        "59000.00",
    )
    logger.info(
        "payload %s",
        {
            "invoice_id": "a4b5c6",
            "vendor_name": "ABC Supplies Pvt Ltd",
            "gstin": "27AAAAA0000A1Z2",
            "grand_total": "59000.00",
            "nested": {"line_description": "Office Chairs", "amount": "5000"},
            "Authorization": "Bearer reviewer-token",
        },
    )
    transcript = "\n".join(record.getMessage() for record in caplog.records)
    for secret in (
        "ABC Supplies",
        "27AAAAA0000A1Z2",
        "INV-1042",
        "59000.00",
        "Office Chairs",
        "reviewer-token",
    ):
        assert secret not in transcript, secret
    # IDs and stages are still useful and must survive.
    assert "a4b5c6" in transcript


def test_pipeline_event_logging_is_ids_only(caplog) -> None:
    caplog.handler.addFilter(LogScrubbingFilter())
    caplog.set_level(logging.DEBUG, logger="veripay.pipeline")
    logger = logging.getLogger("veripay.pipeline")
    log_pipeline_event(
        logger,
        invoice_id="inv-1",
        stage="decided",
        actor="system",
        result="APPROVED",
        reason_code="ALL_CHECKS_PASSED",
    )
    transcript = "\n".join(record.getMessage() for record in caplog.records)
    assert "inv-1" in transcript
    assert "decided" in transcript
    assert "APPROVED" in transcript
    assert "ALL_CHECKS_PASSED" in transcript


async def test_full_fixture_run_does_not_log_invoice_contents(
    session_factory, storage_root, caplog
) -> None:
    caplog.handler.addFilter(LogScrubbingFilter())
    caplog.set_level(logging.DEBUG)
    # Third-party SQL driver debug logs are not application logs; keep the
    # assertion focused on what VeriPay itself emits.
    caplog.set_level(logging.WARNING, logger="aiosqlite")
    caplog.set_level(logging.WARNING, logger="sqlalchemy")
    policy = get_active_policy()
    async with session_factory() as session:
        await load_reference(session)
        await run_document(session, fixtures.clean_text_exact_po(), policy)
        await session.commit()

    transcript = "\n".join(record.getMessage() for record in caplog.records)
    for secret in (
        "ABC Supplies Pvt Ltd",
        "27AAAAA0000A1Z2",
        "INV-1042",
        "59,000.00",
        "59000.00",
        "Office Chairs",
    ):
        assert secret not in transcript, secret


def test_storage_files_are_owner_only(tmp_path: pathlib.Path) -> None:
    path = store_original(text_pdf(), "mode-test", base=tmp_path)
    mode = stat.S_IMODE(path.stat().st_mode)
    assert mode == 0o600


def test_encryption_key_requires_the_cryptography_package(
    tmp_path: pathlib.Path, monkeypatch, storage_root
) -> None:
    try:
        import cryptography  # noqa: F401
    except ImportError:
        monkeypatch.setattr(settings, "storage_encryption_key", "not-a-real-key")
        with pytest.raises(RuntimeError, match="cryptography"):
            store_original(text_pdf(), "enc-test", base=tmp_path)
    else:  # pragma: no cover - exercised only where cryptography is installed
        from cryptography.fernet import Fernet

        monkeypatch.setattr(settings, "storage_encryption_key", Fernet.generate_key().decode())
        data = text_pdf()
        path = store_original(data, "enc-test", base=tmp_path)
        assert b"%PDF-" not in path.read_bytes()
        assert read_bytes(path) == data


async def test_corrupt_and_encrypted_uploads_still_fail_cleanly(
    client: AsyncClient, storage_root
) -> None:
    for data in (b"not a pdf", encrypted_pdf()):
        response = await client.post(
            "/invoices",
            files={"file": ("invoice.pdf", data, "application/pdf")},
            headers=HEADERS,
        )
        assert response.status_code == 415
        assert response.json()["detail"]["reason_code"] == "INPUT_UNREADABLE_FILE"
