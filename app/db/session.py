"""Database configuration, async engine, and session management."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


class Settings(BaseSettings):
    """Application database settings loaded from environment or .env file."""

    database_url: str = "sqlite+aiosqlite:///./veripay_dev.db"
    storage_dir: str = "./var"
    tessdata_dir: str = "./tessdata"
    # Demo token store: comma-separated ``user_id:role:token`` entries.
    # T4.3 replaces this with a real user/session store.
    auth_tokens: str = (
        "reviewer:reviewer:reviewer-token,"
        "approver:approver:approver-token,"
        "approver2:approver:approver2-token"
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


def _configure_sqlite_connection(dbapi_connection: Any, connection_record: Any) -> None:
    """Enable SQLite WAL journal mode and foreign key constraints on connect."""
    del connection_record
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.close()


settings = Settings()

engine: AsyncEngine = create_async_engine(settings.database_url, echo=False)

if settings.database_url.startswith("sqlite"):
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)

AsyncSessionLocal: async_sessionmaker[AsyncSession] = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """Yield an async database session."""
    async with AsyncSessionLocal() as session:
        yield session


__all__ = [
    "AsyncSessionLocal",
    "Settings",
    "engine",
    "get_session",
    "settings",
]
