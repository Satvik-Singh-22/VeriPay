"""Server-rendered reviewer screen (T3.4)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.api.deps import SessionDep
from app.auth import (
    SESSION_COOKIE,
    Principal,
    authenticate,
    optional_user,
    sign_session_cookie,
)
from app.db.repositories import InvoiceRepository
from app.db.session import settings
from app.pipeline.runner import default_ocr_engine, reprocess_from_stage, run_invoice
from app.policy.loader import get_active_policy
from app.review.corrections import apply_correction
from app.review.errors import ReviewError
from app.review.listing import list_invoices
from app.review.payload import build_review_payload
from app.review.po_selection import select_po
from app.review.resolution import resolve

router = APIRouter(tags=["ui"])
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

_LOGIN_PATH = "/login"


def _login_redirect(next_path: str) -> RedirectResponse:
    return RedirectResponse(
        url=f"{_LOGIN_PATH}?next={next_path}", status_code=303
    )


async def _current_user(request: Request) -> Principal | None:
    return await optional_user(request)


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, next: str = "/review") -> Any:
    return templates.TemplateResponse(
        request,
        "login.html",
        {"request": request, "next": next, "error": None},
    )


@router.post("/login", response_class=HTMLResponse)
async def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    next: str = Form("/review"),
) -> Any:
    # The demo token store uses user_id as the password for simplicity.
    principal = authenticate(username, password)
    if principal is None:
        return templates.TemplateResponse(
            request,
            "login.html",
            {
                "request": request,
                "next": next,
                "error": "Unknown user or token. Try reviewer / reviewer-token.",
            },
            status_code=401,
        )
    response = RedirectResponse(url=next or "/review", status_code=303)
    response.set_cookie(
        SESSION_COOKIE,
        sign_session_cookie(principal),
        httponly=True,
        samesite="lax",
        max_age=settings.session_ttl_seconds,
    )
    return response


@router.post("/logout")
async def logout() -> RedirectResponse:
    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE)
    return response


@router.get("/review", response_class=HTMLResponse)
async def review_queue(
    request: Request,
    session: SessionDep,
    status: str | None = Query(default=None),
    decision: str | None = Query(default=None),
    vendor: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
) -> Any:
    principal = await _current_user(request)
    if principal is None:
        return _login_redirect("/review")
    policy = get_active_policy()
    listing = await list_invoices(
        session,
        status=status or None,
        decision=decision or None,
        vendor=vendor or None,
        date_from=date_from or None,
        date_to=date_to or None,
    )
    rows = listing["items"]
    summary = {
        "total": listing["total"],
        "approved": sum(1 for r in rows if r.get("decision") == "APPROVED"),
        "needs_review": sum(1 for r in rows if r.get("decision") == "NEEDS_REVIEW"),
        "rejected": sum(1 for r in rows if r.get("decision") == "REJECTED"),
    }
    return templates.TemplateResponse(
        request,
        "queue.html",
        {
            "request": request,
            "principal": principal,
            "policy": policy,
            "rows": rows,
            "summary": summary,
            "filters": {
                "status": status or "",
                "decision": decision or "",
                "vendor": vendor or "",
                "date_from": date_from or "",
                "date_to": date_to or "",
            },
        },
    )



@router.post("/review/{invoice_id}/reprocess")
async def ui_reprocess(invoice_id: str, request: Request, session: SessionDep) -> RedirectResponse:
    principal = await _current_user(request)
    if principal is None:
        return _login_redirect(f"/review/{invoice_id}")
    invoice = await InvoiceRepository(session).get(invoice_id)
    if invoice is None:
        return RedirectResponse(url="/review", status_code=303)
    form = await request.form()
    policy = get_active_policy()
    try:
        await reprocess_from_stage(
            session,
            invoice.invoice_id,
            str(form.get("stage", "failed")),
            actor=principal.user_id,
        )
        await run_invoice(
            session, invoice.invoice_id, policy, ocr_engine=default_ocr_engine()
        )
    except ValueError as exc:
        await session.rollback()
        return RedirectResponse(
            url=f"/review/{invoice_id}?error={quote(str(exc))}", status_code=303
        )
    await session.commit()
    return RedirectResponse(url=f"/review/{invoice_id}", status_code=303)


@router.post("/review/{invoice_id}/corrections")
async def ui_correct(
    invoice_id: str,
    request: Request,
    session: SessionDep,
) -> RedirectResponse:
    principal = await _current_user(request)
    if principal is None:
        return _login_redirect(f"/review/{invoice_id}")
    form = await request.form()
    policy = get_active_policy()
    invoice = await InvoiceRepository(session).get(invoice_id)
    if invoice is None:
        return RedirectResponse(url="/review", status_code=303)
    try:
        changes = json.loads(str(form.get("changes", "{}")))
        if not isinstance(changes, dict):
            raise ValueError("changes must be a JSON object")
        await apply_correction(
            session,
            invoice,
            policy,
            changes=changes,
            reason=str(form.get("reason", "")),
            actor=principal.user_id,
        )
    except (ReviewError, ValueError, json.JSONDecodeError) as exc:
        message = getattr(exc, "message", str(exc))
        await session.rollback()
        return RedirectResponse(
            url=f"/review/{invoice_id}?error={quote(message)}", status_code=303
        )
    await session.commit()
    return RedirectResponse(url=f"/review/{invoice_id}", status_code=303)

@router.get("/review/{invoice_id}", response_class=HTMLResponse)
async def review_detail(
    invoice_id: str, request: Request, session: SessionDep, error: str | None = None
) -> Any:
    principal = await _current_user(request)
    if principal is None:
        return _login_redirect(f"/review/{invoice_id}")
    invoice = await InvoiceRepository(session).get(invoice_id)
    if invoice is None:
        return RedirectResponse(url="/review", status_code=303)
    policy = get_active_policy()
    payload = await build_review_payload(session, invoice, policy)
    return templates.TemplateResponse(
        request,
        "review.html",
        {
            "request": request,
            "principal": principal,
            "policy": policy,
            "payload": payload,
            "error": error,
            "read_only": False,
        },
    )


@router.get("/invoices/{invoice_id}/result", response_class=HTMLResponse)
async def invoice_result_page(
    invoice_id: str, request: Request, session: SessionDep
) -> Any:
    principal = await _current_user(request)
    if principal is None:
        return _login_redirect(f"/invoices/{invoice_id}/result")
    invoice = await InvoiceRepository(session).get(invoice_id)
    if invoice is None:
        return RedirectResponse(url="/review", status_code=303)
    policy = get_active_policy()
    payload = await build_review_payload(session, invoice, policy)
    return templates.TemplateResponse(
        request,
        "review.html",
        {
            "request": request,
            "principal": principal,
            "policy": policy,
            "payload": payload,
            "error": None,
            "read_only": True,
        },
    )


@router.post("/review/{invoice_id}/select-po")
async def ui_select_po(
    invoice_id: str, request: Request, session: SessionDep
) -> RedirectResponse:
    principal = await _current_user(request)
    if principal is None:
        return _login_redirect(f"/review/{invoice_id}")
    form = await request.form()
    policy = get_active_policy()
    invoice = await InvoiceRepository(session).get(invoice_id)
    if invoice is None:
        return RedirectResponse(url="/review", status_code=303)
    try:
        await select_po(
            session,
            invoice,
            policy,
            po_number=str(form.get("po_number", "")),
            reason=str(form.get("reason", "")),
            actor=principal.user_id,
        )
    except ReviewError as exc:
        await session.rollback()
        return RedirectResponse(
            url=f"/review/{invoice_id}?error={quote(exc.message)}", status_code=303
        )
    await session.commit()
    return RedirectResponse(url=f"/review/{invoice_id}", status_code=303)


@router.post("/review/{invoice_id}/resolution")
async def ui_resolve(
    invoice_id: str, request: Request, session: SessionDep
) -> RedirectResponse:
    principal = await _current_user(request)
    if principal is None:
        return _login_redirect(f"/review/{invoice_id}")
    form = await request.form()
    policy = get_active_policy()
    invoice = await InvoiceRepository(session).get(invoice_id)
    if invoice is None:
        return RedirectResponse(url="/review", status_code=303)
    override_raw = form.get("override")
    override = str(override_raw).lower() in {"true", "on", "1", "yes"}
    try:
        await resolve(
            session,
            invoice,
            policy,
            action=str(form.get("action", "")),
            reason=str(form.get("reason", "")),
            actor=principal.user_id,
            role=principal.role,
            override=override,
        )
    except ReviewError as exc:
        await session.rollback()
        return RedirectResponse(
            url=f"/review/{invoice_id}?error={quote(exc.message)}", status_code=303
        )
    await session.commit()
    return RedirectResponse(url=f"/review/{invoice_id}", status_code=303)


__all__ = ["router"]
