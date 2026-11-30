"""Ingestion and extraction pipeline: intake, stages and the DB-backed runner."""

from app.pipeline.intake import IntakeError, IntakeResult, receive_invoice
from app.pipeline.runner import (
    JobOutcome,
    default_ocr_engine,
    run_all,
    run_invoice,
    run_once,
)
from app.pipeline.stages import (
    STAGES,
    StageError,
    StageResult,
    next_stage,
    run_stage,
)

__all__ = [
    "STAGES",
    "IntakeError",
    "IntakeResult",
    "JobOutcome",
    "StageError",
    "StageResult",
    "default_ocr_engine",
    "next_stage",
    "receive_invoice",
    "run_all",
    "run_invoice",
    "run_once",
    "run_stage",
]
