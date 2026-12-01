"""Shared FastAPI dependencies."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.policy.loader import get_active_policy
from app.policy.schema import Policy

SessionDep = Annotated[AsyncSession, Depends(get_session)]


def policy_dependency() -> Policy:
    """Return the active policy (overridable in tests)."""
    return get_active_policy()


PolicyDep = Annotated[Policy, Depends(policy_dependency)]


__all__ = ["PolicyDep", "SessionDep", "policy_dependency"]
