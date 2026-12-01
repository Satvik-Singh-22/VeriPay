"""Helpers for running generated documents through the real pipeline."""

from __future__ import annotations

import pathlib
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.invoice import CanonicalInvoice
from app.db.importers import import_reference_csv
from app.db.models import DecisionRun, Extraction, ValidationResult
from app.pipeline.intake import receive_invoice
from app.pipeline.runner import run_invoice
from app.policy.schema import Policy

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
REFERENCE_DIR = REPO_ROOT / "fixtures" / "reference"


@dataclass(frozen=True)
class PipelineRun:
    """Outcome of one generated document through the pipeline."""

    invoice_id: str
    status: str
    decision: str
    reason_codes: list[str]
    failed_reason_codes: list[str]
    canonical: CanonicalInvoice
    extraction_id: str
    decision_run_id: str


async def load_reference(session: AsyncSession) -> None:
    """Load the synthetic vendor/PO reference data into the test database."""
    report = await import_reference_csv(session, REFERENCE_DIR)
    await session.commit()
    assert report.errors == [], report.errors


async def run_document(session: AsyncSession, data: bytes, policy: Policy) -> PipelineRun:
    """Upload and fully process one PDF, returning the persisted decision."""
    intake = await receive_invoice(session, data, policy)
    await run_invoice(session, intake.invoice_id, policy)

    extraction = (
        await session.execute(
            select(Extraction)
            .where(Extraction.invoice_id == intake.invoice_id)
            .order_by(Extraction.version.desc())
            .limit(1)
        )
    ).scalar_one()

    run = (
        await session.execute(
            select(DecisionRun)
            .where(DecisionRun.invoice_id == intake.invoice_id)
            .order_by(DecisionRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one()

    results = list(
        (
            await session.execute(
                select(ValidationResult).where(
                    ValidationResult.decision_run_id == run.decision_run_id
                )
            )
        )
        .scalars()
        .all()
    )
    reason_codes = [row.reason_code for row in results if row.reason_code is not None]
    failed = [row.reason_code for row in results if row.status == "failed"]

    return PipelineRun(
        invoice_id=intake.invoice_id,
        status=intake.status,
        decision=run.decision,
        reason_codes=reason_codes,
        failed_reason_codes=[code for code in failed if code is not None],
        canonical=CanonicalInvoice.model_validate(extraction.canonical_json),
        extraction_id=extraction.extraction_id,
        decision_run_id=run.decision_run_id,
    )


def variance_inputs(session_results: list[Any]) -> dict[str, Any] | None:
    """Return the inputs of the AMOUNT_VARIANCE finding, if present."""
    for row in session_results:
        if getattr(row, "rule_id", None) == "AMOUNT_VARIANCE":
            return row.inputs_json
    return None


__all__ = ["PipelineRun", "load_reference", "run_document"]
