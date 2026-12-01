"""Authentication and role checks for the review workflow.

The token store is configuration-based until T4.3 replaces it with a real user
store. Tokens are accepted as ``Authorization: Bearer`` or as the HttpOnly
session cookie set by the login page.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status

from app.db.session import settings

SESSION_COOKIE = "veripay_session"
VALID_ROLES = frozenset({"reviewer", "approver"})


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
    if not token:
        return None
    return token_store().get(token)


def authenticate(user_id: str, token: str) -> Principal | None:
    """Return the principal when the token belongs to *user_id*."""
    principal = lookup_token(token)
    if principal is None or principal.user_id != user_id:
        return None
    return principal


def _token_from_request(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if header and header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.cookies.get(SESSION_COOKIE)


async def optional_user(request: Request) -> Principal | None:
    """Return the caller, or ``None`` when unauthenticated."""
    return lookup_token(_token_from_request(request))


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
    "token_store",
]
