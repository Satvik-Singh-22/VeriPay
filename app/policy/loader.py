"""Policy YAML loader, in-process cache, and database versioning."""

from __future__ import annotations

import threading
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import PolicyVersion
from app.policy.schema import Policy

DEFAULT_POLICY_PATH = Path(__file__).resolve().parents[2] / "policy" / "policy.yaml"

_cache_lock = threading.Lock()
_policy_cache: dict[Path, Policy] = {}


class _PolicyYamlLoader(yaml.SafeLoader):  # type: ignore[misc]
    """Safe YAML loader that parses floating-point scalars as Decimal."""


def _construct_decimal(loader: yaml.Loader, node: yaml.Node) -> Decimal:
    return Decimal(loader.construct_scalar(node))


_PolicyYamlLoader.add_constructor("tag:yaml.org,2002:float", _construct_decimal)


def _load_policy_yaml(text: str) -> Any:
    return yaml.load(text, Loader=_PolicyYamlLoader)


def load_policy(path: Path = DEFAULT_POLICY_PATH) -> Policy:
    """Load and validate a policy YAML file from disk."""
    raw_text = Path(path).read_text(encoding="utf-8")
    return Policy.model_validate(_load_policy_yaml(raw_text))


def get_active_policy(path: Path = DEFAULT_POLICY_PATH) -> Policy:
    """Return the cached Policy for the resolved path, loading if uncached or path changed."""
    resolved_path = Path(path).resolve()
    with _cache_lock:
        cached = _policy_cache.get(resolved_path)
        if cached is not None:
            return cached

    loaded = load_policy(resolved_path)
    with _cache_lock:
        cached = _policy_cache.get(resolved_path)
        if cached is not None:
            return cached
        _policy_cache[resolved_path] = loaded
        return loaded


def clear_policy_cache() -> None:
    """Clear all cached policies so subsequent lookups reload from disk."""
    with _cache_lock:
        _policy_cache.clear()


async def publish_policy_version(
    session: AsyncSession,
    yaml_text: str,
    created_by: str | None = None,
) -> PolicyVersion:
    """Validate yaml_text and persist a PolicyVersion row.

    If policy_version does not exist, inserts and flushes a new PolicyVersion row.
    If the same policy_version already exists with identical YAML, returns the existing row.
    If the same policy_version already exists with different YAML, raises ValueError.
    """
    policy = Policy.model_validate(_load_policy_yaml(yaml_text))

    stmt = select(PolicyVersion).where(PolicyVersion.policy_version == policy.policy_version)
    result = await session.execute(stmt)
    existing = result.scalar_one_or_none()

    if existing is not None:
        if existing.content_yaml == yaml_text:
            return existing
        raise ValueError(
            f"policy_version {policy.policy_version} already exists with different YAML content"
        )

    version_row = PolicyVersion(
        policy_version=policy.policy_version,
        content_yaml=yaml_text,
        created_by=created_by,
    )
    session.add(version_row)
    await session.flush()
    await session.refresh(version_row)
    return version_row


async def get_latest_policy_version(session: AsyncSession) -> Policy | None:
    """Fetch and validate the highest policy_version from policy_versions, if present."""
    stmt = select(PolicyVersion).order_by(PolicyVersion.policy_version.desc()).limit(1)
    result = await session.execute(stmt)
    latest = result.scalar_one_or_none()
    if latest is None:
        return None
    return Policy.model_validate(_load_policy_yaml(latest.content_yaml))


__all__ = [
    "DEFAULT_POLICY_PATH",
    "clear_policy_cache",
    "get_active_policy",
    "get_latest_policy_version",
    "load_policy",
    "publish_policy_version",
]
