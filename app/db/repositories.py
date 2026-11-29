"""Database repositories for VeriPay."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Extraction


class ExtractionRepository:
    """Repository for immutable Extraction records.

    Updates and deletes are intentionally omitted so extraction versions
    remain append-only.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        invoice_id: str,
        version: int,
        source: str,
        canonical_json: dict[str, Any],
        created_by: str | None = None,
        extraction_id: str | None = None,
    ) -> Extraction:
        """Persist a new extraction version and flush it to the session."""
        extraction = Extraction(
            invoice_id=invoice_id,
            version=version,
            source=source,
            canonical_json=canonical_json,
            created_by=created_by,
        )
        if extraction_id is not None:
            extraction.extraction_id = extraction_id
        self._session.add(extraction)
        await self._session.flush()
        await self._session.refresh(extraction)
        return extraction

    async def get(self, extraction_id: str) -> Extraction | None:
        """Fetch an extraction by its primary key."""
        stmt = select(Extraction).where(Extraction.extraction_id == extraction_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_for_invoice(self, invoice_id: str) -> list[Extraction]:
        """List all extraction versions for an invoice ordered by version ascending."""
        stmt = (
            select(Extraction)
            .where(Extraction.invoice_id == invoice_id)
            .order_by(Extraction.version.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())


__all__ = ["ExtractionRepository"]
