"""Authentication, roles and signed session cookies.

Tokens are accepted as ``Authorization: Bearer`` or as an HMAC-SHA256 signed,
expiring HttpOnly session cookie set by the login page. The token store is
configuration-based (``AUTH_TOKENS``) for the demo.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status

from app.db.session import settings

SESSION_COOKIE = "veripay_session"
VALID_ROLES = frozenset({"reviewer", "approver"})
_CLOCK_SKEW_SECONDS = 0


@dataclass(frozen=True)
class Principal:
    """The authenticated caller."""

    user_id: str
    role: str
    token: str = field(default="", repr=False, compare=False)

    @property
    def is_approver(self) -> bool:
        return self.role == "approver"


def parse_tokens(raw: str) -> dict[str, Principal]:
    """Parse ``user_id:role:token`` entries into a token lookup."""
    principals: dict[str, Principal] = {}
    for entry in raw.split(","):
        parts = entry.strip().split(":")
        if len(parts) != 3:
            continue
        user_id, role, token = (part.strip() for part in parts)
        if not user_id or not token or role not in VALID_ROLES:
            continue
        principals[token] = Principal(user_id=user_id, role=role, token=token)
    return principals


def token_store() -> dict[str, Principal]:
    """Return the configured token lookup (re-read so tests can override settings)."""
    return parse_tokens(settings.auth_tokens)


def lookup_token(token: str | None) -> Principal | None:
    """Return the principal for *token*, comparing in constant time."""
    if not token:
        return None
    for candidate, principal in token_store().items():
        if hmac.compare_digest(candidate, token):
            return principal
    return None


def authenticate(user_id: str, token: str) -> Principal | None:
    """Return the principal when the token belongs to *user_id*."""
    principal = lookup_token(token)
    if principal is None or principal.user_id != user_id:
        return None
    return principal


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(raw: str) -> bytes:
    padding = "=" * (-len(raw) % 4)
    return base64.urlsafe_b64decode(raw + padding)


def _signature(body: str) -> str:
    return hmac.new(
        settings.secret_key.encode("utf-8"),
        body.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()


def sign_session_cookie(
    principal: Principal,
    *,
    ttl_seconds: int | None = None,
    now: int | None = None,
) -> str:
    """Return ``base64url(payload).hmac_sha256`` for *principal*.

    The payload carries the user id, role and an expiry; nothing else.
    """
    if principal.role not in VALID_ROLES:
        raise ValueError(f"invalid role {principal.role!r}")
    issued = int(time.time() if now is None else now)
    ttl = settings.session_ttl_seconds if ttl_seconds is None else ttl_seconds
    payload = {
        "sub": principal.user_id,
        "role": principal.role,
        "exp": issued + ttl,
    }
    body = _b64encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    return f"{body}.{_signature(body)}"


def verify_session_cookie(value: str | None) -> Principal | None:
    """Verify a signed cookie and return its principal, or ``None``."""
    if not value or "." not in value:
        return None
    body, signature = value.rsplit(".", 1)
    try:
        expected = _signature(body)
    except (UnicodeEncodeError, AttributeError):
        return None
    if not hmac.compare_digest(expected, signature):
        return None
    try:
        payload = json.loads(_b64decode(body))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    user_id = payload.get("sub")
    role = payload.get("role")
    expires = payload.get("exp")
    if not isinstance(user_id, str) or not user_id:
        return None
    if not isinstance(role, str) or role not in VALID_ROLES:
        return None
    if not isinstance(expires, int) or expires + _CLOCK_SKEW_SECONDS <= int(time.time()):
        return None
    return Principal(user_id=user_id, role=role)


def _bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if header and header.lower().startswith("bearer "):
        return header[7:].strip()
    return None


def _principal_from_request(request: Request) -> Principal | None:
    token = _bearer_token(request)
    if token is not None:
        return lookup_token(token)
    return verify_session_cookie(request.cookies.get(SESSION_COOKIE))


async def optional_user(request: Request) -> Principal | None:
    """Return the caller, or ``None`` when unauthenticated."""
    return _principal_from_request(request)


async def current_user(
    principal: Annotated[Principal | None, Depends(optional_user)],
) -> Principal:
    """Require an authenticated caller for JSON endpoints."""
    if principal is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "authentication required", "reason_code": "UNAUTHENTICATED"},
            headers={"WWW-Authenticate": "Bearer"},
        )
    return principal


def require_role(*roles: str) -> Callable[..., Any]:
    """Build a dependency that requires one of *roles*."""
    allowed = frozenset(roles)

    async def dependency(
        principal: Annotated[Principal, Depends(current_user)],
    ) -> Principal:
        if principal.role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": "role not permitted",
                    "reason_code": "FORBIDDEN",
                },
            )
        return principal

    return dependency


CurrentUser = Annotated[Principal, Depends(current_user)]
ReviewerUser = Annotated[Principal, Depends(require_role("reviewer", "approver"))]
ApproverUser = Annotated[Principal, Depends(require_role("approver"))]


__all__ = [
    "ApproverUser",
    "CurrentUser",
    "Principal",
    "ReviewerUser",
    "SESSION_COOKIE",
    "authenticate",
    "current_user",
    "lookup_token",
    "optional_user",
    "parse_tokens",
    "require_role",
    "sign_session_cookie",
    "token_store",
    "verify_session_cookie",
]
