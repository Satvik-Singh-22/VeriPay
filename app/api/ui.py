"""Server-rendered reviewer interface (T3.4, refreshed in T4.6)."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote, urlencode

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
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
from app.pipeline.intake import IntakeError, receive_invoice
from app.pipeline.runner import default_ocr_engine, reprocess_from_stage, run_invoice
from app.policy.loader import get_active_policy
from app.policy.schema import Policy
from app.review.corrections import apply_correction
from app.review.errors import ReviewError
from app.review.listing import list_invoices
from app.review.payload import build_review_payload
from app.review.po_selection import select_po
from app.review.resolution import resolve

router = APIRouter(tags=["ui"])
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

_LOGIN_PATH = "/login"
_QUEUE_PAGE_SIZE = 25
_TERMINAL_STATUSES = frozenset({"approved", "rejected"})

FIELD_LABELS: dict[str, str] = {
    "vendor.name": "Vendor name",
    "vendor.tax_id": "Vendor tax ID",
    "invoice_number": "Invoice number",
    "invoice_date": "Invoice date",
    "due_date": "Due date",
    "po_number": "PO number on invoice",
    "currency": "Currency",
    "subtotal": "Subtotal",
    "tax.total": "Tax total",
    "grand_total": "Grand total",
}
MONEY_FIELDS: tuple[str, ...] = ("subtotal", "tax.total", "grand_total")
DATE_FIELDS: tuple[str, ...] = ("invoice_date", "due_date")

DECISION_LABELS: dict[str, str] = {
    "APPROVED": "Approved",
    "NEEDS_REVIEW": "Needs review",
    "REJECTED": "Rejected",
}
STATUS_LABELS: dict[str, str] = {
    "received": "Received",
    "typed": "Typed",
    "text_extracted": "Text read",
    "fields_extracted": "Fields extracted",
    "normalised": "Normalised",
    "evidence_gathered": "Evidence gathered",
    "decided": "Decided",
    "in_review": "In review",
    "approved": "Approved",
    "rejected": "Rejected",
}
DUPLICATE_LABELS: dict[str, str] = {
    "exact": "Exact duplicate",
    "likely": "Likely duplicate",
    "number_reuse": "Invoice number reused",
    "possible": "Possible duplicate",
}
VENDOR_LABELS: dict[str, str] = {
    "matched_vendor_id": "Vendor ID",
    "matched_vendor_name": "Matched vendor",
    "match_basis": "Match basis",
    "status": "Vendor status",
    "tax_id_match": "Tax ID match",
    "bank_details_changed": "Bank details changed",
    "vendor_po_mismatch": "Vendor differs from the PO",
    "is_unknown": "Unknown vendor",
}
FINANCIAL_LABELS: dict[str, str] = {
    "invoice": "Invoice total",
    "expected": "Expected total",
    "variance": "Variance",
    "variance_pct": "Variance",
    "po_total_value": "PO total value",
    "remaining_amount": "PO balance remaining",
    "remaining_qty": "PO quantity remaining",
    "po_tax_basis": "PO tax basis",
    "selected_po": "Selected PO",
    "selection_basis": "Selection basis",
}
_PIPELINE_STAGES: tuple[str, ...] = (
    "typed",
    "text_extracted",
    "fields_extracted",
    "normalised",
    "evidence_gathered",
    "decided",
)
_STAGE_LABELS: tuple[tuple[str, str], ...] = (
    ("received", "Received"),
    ("typed", "Typed"),
    ("text_extracted", "Text read"),
    ("fields_extracted", "Fields extracted"),
    ("normalised", "Normalised"),
    ("evidence_gathered", "Evidence"),
    ("decided", "Decision"),
)


# --------------------------------------------------------------------------- #
# Template helpers
# --------------------------------------------------------------------------- #


def _money(value: Any, currency: str | None = None) -> str:
    """Format an amount with grouped digits, preserving the stated scale."""
    if value is None or value == "":
        return "—"
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return str(value)
    text = f"{amount:,}"
    return f"{currency} {text}" if currency else text


def _short_date(value: Any) -> str:
    """Render an ISO date or timestamp in a compact human form."""
    if not value:
        return "—"
    raw = str(value)
    parsed: datetime
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.combine(datetime.fromisoformat(raw).date(), datetime.min.time())
        except ValueError:
            return raw
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone()
    if parsed.hour == 0 and parsed.minute == 0 and parsed.second == 0:
        return f"{parsed.day} {parsed.strftime('%b %Y')}"
    return f"{parsed.day} {parsed.strftime('%b %Y')}, {parsed.strftime('%H:%M')}"


def _field_label(path: str) -> str:
    return FIELD_LABELS.get(path, path)


def _humanize(value: str) -> str:
    return value.replace("_", " ").strip().capitalize()


def _pretty_json(value: Any) -> str:
    if value is None:
        return "—"
    try:
        return json.dumps(value, indent=2, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return str(value)


def _field_value(payload: dict[str, Any], path: str) -> Any:
    for field in payload["fields"]:
        if field["path"] == path:
            return field["value"]
    return None


def _decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


templates.env.filters["money"] = _money
templates.env.filters["short_date"] = _short_date
templates.env.filters["field_label"] = _field_label
templates.env.filters["humanize"] = _humanize
templates.env.filters["pretty_json"] = _pretty_json


def _decision_mix(counts: dict[str, int], total: int) -> list[dict[str, Any]]:
    if total <= 0:
        return []
    segments = (
        ("approved", "Approved", counts["approved"]),
        ("needs_review", "Needs review", counts["needs_review"]),
        ("rejected", "Rejected", counts["rejected"]),
        ("undecided", "In progress", counts["undecided"]),
    )
    return [
        {
            "key": key,
            "label": label,
            "count": count,
            "pct": round(count / total * 100, 2),
        }
        for key, label, count in segments
        if count
    ]


def _stage_rail(payload: dict[str, Any]) -> list[dict[str, str]]:
    status = str(payload["invoice"]["status"])
    failed = payload.get("processing_error")
    failed_stage = str(failed["stage"]) if isinstance(failed, dict) else None
    names = [name for name, _ in _STAGE_LABELS]
    done_index = len(names)

    if failed_stage in names:
        failed_index = names.index(failed_stage)
    else:
        failed_index = -1
        if status in _TERMINAL_STATUSES or status == "in_review":
            done_index = len(names)
        elif status in _PIPELINE_STAGES:
            done_index = _PIPELINE_STAGES.index(status) + 2
        else:
            done_index = 1

    rail: list[dict[str, str]] = []
    for index, (name, label) in enumerate(_STAGE_LABELS):
        if failed_index >= 0:
            if index == failed_index:
                state = "failed"
            elif index < failed_index:
                state = "done"
            else:
                state = "pending"
        elif index < done_index:
            state = "done"
        elif index == done_index:
            state = "current"
        else:
            state = "pending"
        rail.append({"name": name, "label": label, "state": state})
    return rail


def _approval_context(
    payload: dict[str, Any], principal: Principal, policy: Policy, currency: str | None
) -> dict[str, Any]:
    status = str(payload["invoice"]["status"])
    decision = payload["decision"]["decision"]
    actions = payload["review_actions"]
    mine = [action for action in actions if action["reviewer_id"] == principal.user_id]
    changed_by_me = any(
        action["action"] in {"correct_field", "select_po"} for action in mine
    )
    approved_by_me = any(action["action"] == "approve" for action in mine)
    total = _decimal(_field_value(payload, "grand_total"))
    threshold = policy.approval.second_approver_threshold
    second_approver = total is not None and total >= threshold

    block_reason: str | None = None
    if status in _TERMINAL_STATUSES:
        block_reason = "This invoice is already resolved."
    elif principal.role != "approver":
        block_reason = "Only an approver can approve"
    elif changed_by_me:
        block_reason = (
            "You corrected or re-selected the PO on this invoice; "
            "another approver must approve it"
        )
    elif decision == "REJECTED":
        block_reason = "The engine rejected this invoice; approving requires an explicit override"
    elif approved_by_me and second_approver:
        block_reason = "Your approval is recorded; a second approver is still needed"

    return {
        "can_approve": block_reason is None,
        "approve_block_reason": block_reason,
        "second_approver": second_approver,
        "threshold_display": _money(threshold, currency),
        "approved_by_me": approved_by_me,
        "terminal": status in _TERMINAL_STATUSES,
    }


def _editable_paths(payload: dict[str, Any]) -> list[dict[str, str]]:
    entries = [
        {"path": field["path"], "label": _field_label(field["path"])}
        for field in payload["fields"]
    ]
    for line in payload["lines"]:
        index = line["index"]
        for name, label in (
            ("description", "description"),
            ("quantity", "quantity"),
            ("unit_price", "unit price"),
            ("line_total", "line total"),
        ):
            entries.append(
                {
                    "path": f"line_items[{index}].{name}",
                    "label": f"Line {index + 1} {label}",
                }
            )
    return entries


def _vendor_rows(vendor: dict[str, Any]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for key, value in vendor.items():
        label = VENDOR_LABELS.get(key, _humanize(key))
        tone = "neutral"
        if key == "status" and isinstance(value, str):
            tone = {"approved": "good", "pending": "warn", "blocked": "bad"}.get(value, "neutral")
            display = value
        elif isinstance(value, bool):
            display = "Yes" if value else "No"
            if key == "tax_id_match":
                tone = "good" if value else "bad"
            elif key in {"bank_details_changed", "vendor_po_mismatch", "is_unknown"}:
                tone = "bad" if value else "good"
        elif value is None:
            display = "Not comparable" if key == "tax_id_match" else "—"
        else:
            display = str(value)
        rows.append({"key": key, "label": label, "value": display, "tone": tone})
    return rows


def _financial_rows(financial: dict[str, Any], currency: str | None) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for key, label in FINANCIAL_LABELS.items():
        if key not in financial:
            continue
        value = financial[key]
        if value is None:
            display = "—"
        elif key in {"invoice", "expected", "variance", "po_total_value", "remaining_amount"}:
            display = _money(value, currency)
        elif key == "variance_pct":
            display = f"{value}%"
        else:
            display = str(value)
        rows.append({"key": key, "label": label, "value": display})
    for key, value in financial.items():
        if key in FINANCIAL_LABELS:
            continue
        rows.append(
            {
                "key": key,
                "label": _humanize(key),
                "value": "—" if value is None else str(value),
            }
        )
    return rows


def _amount_check(payload: dict[str, Any]) -> dict[str, Any] | None:
    for group in ("failed", "passed", "skipped"):
        for result in payload["validation"][group]:
            if result["rule_id"] == "AMOUNT_VARIANCE":
                entry: dict[str, Any] = result
                return entry
    return None


_SEVERITY_ORDER = {"reject": 0, "high": 0, "review": 1, "medium": 1, "low": 2}
_SEVERITY_TONE = {
    "reject": "high",
    "high": "high",
    "review": "medium",
    "medium": "medium",
    "low": "low",
}
_SEVERITY_LABEL = {"high": "Blocking", "medium": "Review", "low": "Note"}


def _display_input(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value) or "—"
    return str(value)


def _findings(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten every reason a reviewer should look at, worst first."""
    findings: list[dict[str, Any]] = []

    for rule in payload["validation"]["failed"]:
        raw_severity = str(rule.get("severity") or "review").lower()
        tone = _SEVERITY_TONE.get(raw_severity, "medium")
        inputs = rule.get("inputs")
        cleaned: dict[str, str] = {}
        if isinstance(inputs, dict):
            cleaned = {
                str(key): _display_input(value)
                for key, value in inputs.items()
                if key != "missing"
            }
        findings.append(
            {
                "severity": tone,
                "label": _SEVERITY_LABEL[tone],
                "code": str(rule.get("reason_code") or rule.get("rule_id") or "RULE"),
                "message": str(rule.get("message") or ""),
                "inputs": cleaned,
            }
        )

    vendor = payload.get("vendor") or {}
    for key, message in (
        ("bank_details_changed", "Bank details differ from the vendor register."),
        ("vendor_po_mismatch", "The invoice vendor differs from the selected PO vendor."),
        ("is_unknown", "The vendor is not in the register."),
    ):
        if vendor.get(key):
            findings.append(
                {
                    "severity": "high",
                    "label": _SEVERITY_LABEL["high"],
                    "code": key.upper(),
                    "message": message,
                    "inputs": {},
                }
            )
    if vendor.get("status") == "blocked":
        findings.append(
            {
                "severity": "high",
                "label": _SEVERITY_LABEL["high"],
                "code": "VENDOR_BLOCKED",
                "message": "The vendor is blocked in the register.",
                "inputs": {},
            }
        )

    duplicates = payload.get("duplicates") or {}
    has_duplicate_rule = any(
        "DUPLICATE" in str(rule.get("reason_code") or rule.get("rule_id") or "")
        for rule in payload["validation"]["failed"]
    )
    for hit in duplicates.get("hits", []):
        if has_duplicate_rule:
            break
        classification = str(hit.get("classification") or "possible")
        tone = "high" if classification in {"exact", "number_reuse"} else "medium"
        findings.append(
            {
                "severity": tone,
                "label": _SEVERITY_LABEL[tone],
                "code": f"DUPLICATE_{classification.upper()}",
                "message": "This invoice resembles one already in the ledger.",
                "inputs": {
                    "matched fields": ", ".join(hit.get("matched_fields") or []) or "—"
                },
            }
        )

    error = payload.get("processing_error")
    if isinstance(error, dict):
        findings.append(
            {
                "severity": "high",
                "label": _SEVERITY_LABEL["high"],
                "code": f"PROCESSING_ERROR_{str(error.get('stage') or '').upper()}",
                "message": str(error.get("error") or "The pipeline stopped."),
                "inputs": {},
            }
        )

    findings.sort(key=lambda item: _SEVERITY_ORDER.get(item["severity"], 1))
    return findings


def _review_context(
    payload: dict[str, Any],
    principal: Principal,
    policy: Policy,
    *,
    read_only: bool,
    error: str | None,
) -> dict[str, Any]:
    currency = _field_value(payload, "currency")
    status = str(payload["invoice"]["status"])
    decision = payload["decision"]["decision"]
    return {
        "payload": payload,
        "principal": principal,
        "policy": policy,
        "error": error,
        "read_only": read_only,
        "stage_rail": _stage_rail(payload),
        "findings": _findings(payload),
        "decision_label": DECISION_LABELS.get(str(decision or ""), "Pending"),
        "approval": _approval_context(payload, principal, policy, currency),
        "currency": currency,
        "vendor_name": _field_value(payload, "vendor.name"),
        "invoice_number": _field_value(payload, "invoice_number"),
        "short_id": payload["invoice"]["invoice_id"][:8],
        "subtotal": _field_value(payload, "subtotal"),
        "tax_total": _field_value(payload, "tax.total"),
        "grand_total": _field_value(payload, "grand_total"),
        "money_fields": MONEY_FIELDS,
        "date_fields": DATE_FIELDS,
        "editable_paths": _editable_paths(payload),
        "duplicate_labels": DUPLICATE_LABELS,
        "vendor_rows": _vendor_rows(payload["vendor"]),
        "financial_rows": _financial_rows(payload["financial"], currency),
        "amount_check": _amount_check(payload),
        "can_edit": not read_only and status not in _TERMINAL_STATUSES,
        "status_label": STATUS_LABELS.get(status, _humanize(status)),
    }


# --------------------------------------------------------------------------- #
# Auth
# --------------------------------------------------------------------------- #


def _login_redirect(next_path: str) -> RedirectResponse:
    return RedirectResponse(url=f"{_LOGIN_PATH}?next={next_path}", status_code=303)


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


# --------------------------------------------------------------------------- #
# Queue and upload
# --------------------------------------------------------------------------- #


@router.get("/review", response_class=HTMLResponse)
async def review_queue(
    request: Request,
    session: SessionDep,
    status: str | None = Query(default=None),
    decision: str | None = Query(default=None),
    vendor: str | None = Query(default=None),
    q: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    upload_error: str | None = Query(default=None),
) -> Any:
    principal = await _current_user(request)
    if principal is None:
        return _login_redirect("/review")
    policy = get_active_policy()
    filters = {
        "status": status or "",
        "decision": decision or "",
        "vendor": vendor or "",
        "q": q or "",
        "date_from": date_from or "",
        "date_to": date_to or "",
    }

    listing = await list_invoices(
        session,
        status=status or None,
        decision=decision or None,
        vendor=vendor or None,
        q=q or None,
        date_from=date_from or None,
        date_to=date_to or None,
        limit=_QUEUE_PAGE_SIZE,
        offset=(page - 1) * _QUEUE_PAGE_SIZE,
    )
    pages = max(1, (listing["total"] + _QUEUE_PAGE_SIZE - 1) // _QUEUE_PAGE_SIZE)
    if page > pages and listing["total"]:
        page = pages
        listing = await list_invoices(
            session,
            status=status or None,
            decision=decision or None,
            vendor=vendor or None,
            q=q or None,
            date_from=date_from or None,
            date_to=date_to or None,
            limit=_QUEUE_PAGE_SIZE,
            offset=(page - 1) * _QUEUE_PAGE_SIZE,
        )

    counts = listing["counts"]
    return templates.TemplateResponse(
        request,
        "queue.html",
        {
            "request": request,
            "principal": principal,
            "policy": policy,
            "rows": listing["items"],
            "summary": counts,
            "total": listing["total"],
            "mix": _decision_mix(counts, listing["total"]),
            "filters": filters,
            "has_filters": any(filters.values()),
            "query_string": urlencode({key: value for key, value in filters.items() if value}),
            "page": page,
            "pages": pages,
            "page_start": (page - 1) * _QUEUE_PAGE_SIZE + 1 if listing["total"] else 0,
            "page_end": min(page * _QUEUE_PAGE_SIZE, listing["total"]),
            "decision_labels": DECISION_LABELS,
            "status_labels": STATUS_LABELS,
            "max_file_mb": policy.intake.max_file_mb,
            "upload_error": upload_error,
        },
    )


@router.post("/review/upload")
async def ui_upload(
    request: Request,
    session: SessionDep,
    file: Annotated[UploadFile, File(...)],
) -> RedirectResponse:
    """Accept a dropped PDF, run the pipeline for it and open its review page."""
    principal = await _current_user(request)
    if principal is None:
        return _login_redirect("/review")
    policy = get_active_policy()
    data = await file.read()
    try:
        intake = await receive_invoice(session, data, policy, actor=principal.user_id)
    except IntakeError as exc:
        await session.commit()
        return RedirectResponse(
            url=f"/review?upload_error={quote(exc.message)}", status_code=303
        )
    await session.commit()
    await run_invoice(
        session,
        intake.invoice_id,
        policy,
        ocr_engine=default_ocr_engine(),
        reset_stale=False,
    )
    await session.commit()
    return RedirectResponse(url=f"/review/{intake.invoice_id}", status_code=303)


# --------------------------------------------------------------------------- #
# Review actions
# --------------------------------------------------------------------------- #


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
    context = _review_context(payload, principal, policy, read_only=False, error=error)
    return templates.TemplateResponse(request, "review.html", context)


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
    context = _review_context(payload, principal, policy, read_only=True, error=None)
    return templates.TemplateResponse(request, "review.html", context)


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
