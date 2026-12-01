"""Run every labelled fixture and report the Spec s11 metrics.

Usage::

    python -m scripts.run_fixtures
    python -m scripts.run_fixtures --write-report docs/METRICS.md

The runner uses an isolated temporary SQLite database and storage directory, so
it never touches the development database or ``var/``. Each fixture group starts
from a clean database with the reference CSVs loaded, which keeps reservation
and duplicate outcomes deterministic.

Exit status is non-zero when any fixture fails or when the false approval rate
is above zero.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.contracts.invoice import CanonicalInvoice
from app.db.base import Base
from app.db.importers import import_reference_csv
from app.db.models import DecisionRun, Extraction, ValidationResult
from app.db.session import settings
from app.pipeline.intake import IntakeError, receive_invoice
from app.pipeline.runner import run_invoice
from app.policy.loader import get_active_policy
from app.policy.schema import Policy
from tests.support import fixtures

REPO_ROOT = Path(__file__).resolve().parents[1]
EXPECTED_DIR = REPO_ROOT / "fixtures" / "expected"
CORPUS_DIR = REPO_ROOT / "fixtures" / "corpus"
REFERENCE_DIR = REPO_ROOT / "fixtures" / "reference"

DUPLICATE_CODES = frozenset(
    {"DUPLICATE_CONFIRMED", "DUPLICATE_LIKELY", "INVOICE_NUMBER_REUSED"}
)
CRITICAL_FIELDS = (
    "vendor_name",
    "invoice_number",
    "invoice_date",
    "po_number",
    "currency",
    "grand_total",
)
FINANCIAL_FIELDS = ("subtotal", "tax_total", "grand_total")


@dataclass
class DocumentOutcome:
    """One document's expected and actual result."""

    fixture_id: str
    source: str
    document: str
    expected_decisions: tuple[str, ...]
    expected_reason_codes: tuple[str, ...]
    expected_intake_error: str | None
    expected_canonical: dict[str, Any] | None
    actual_decision: str | None = None
    actual_reason_codes: tuple[str, ...] = ()
    actual_canonical: dict[str, Any] | None = None
    intake_error: str | None = None
    duration_ms: float = 0.0
    failures: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.failures


@dataclass
class Metrics:
    """The eight metrics required by Spec s11."""

    total_documents: int
    false_approval_rate: float
    critical_field_accuracy: float
    po_match_accuracy: float
    duplicate_precision: float
    duplicate_recall: float
    financial_accuracy: float
    auto_approval_rate: float
    review_rate: float
    average_processing_ms: float


def _canonical_snapshot(invoice: CanonicalInvoice) -> dict[str, Any]:
    tax = invoice.tax
    return {
        "document_type": invoice.document_type,
        "vendor_name": invoice.vendor.name,
        "vendor_tax_id": invoice.vendor.tax_id,
        "invoice_number": invoice.invoice_number,
        "invoice_date": invoice.invoice_date.isoformat() if invoice.invoice_date else None,
        "po_number": invoice.po_number,
        "currency": invoice.currency,
        "subtotal": str(invoice.subtotal) if invoice.subtotal is not None else None,
        "tax_total": str(tax.total) if tax and tax.total is not None else None,
        "grand_total": str(invoice.grand_total) if invoice.grand_total is not None else None,
        "line_items": [
            {
                "description": item.description,
                "quantity": str(item.quantity) if item.quantity is not None else None,
                "unit": item.unit,
                "unit_price": str(item.unit_price) if item.unit_price is not None else None,
                "tax_rate": str(item.tax_rate) if item.tax_rate is not None else None,
                "tax_amount": str(item.tax_amount) if item.tax_amount is not None else None,
                "line_total": str(item.line_total) if item.line_total is not None else None,
            }
            for item in invoice.line_items
        ],
    }


def load_descriptors(directory: Path, *, source: str) -> list[dict[str, Any]]:
    """Load and validate labelled fixture descriptors from *directory*."""
    descriptors: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        data["_source"] = source
        data["_path"] = str(path)
        if not data.get("documents"):
            raise ValueError(f"{path} has no documents")
        descriptors.append(data)
    return descriptors


def _compare(outcome: DocumentOutcome) -> None:
    """Populate ``outcome.failures`` with human-readable differences."""
    expected_codes = set(outcome.expected_reason_codes)
    if outcome.expected_intake_error is not None:
        if outcome.intake_error != outcome.expected_intake_error:
            outcome.failures.append(
                f"intake error {outcome.intake_error!r} != {outcome.expected_intake_error!r}"
            )
        if "REJECTED" not in outcome.expected_decisions:
            outcome.failures.append("intake-error fixture must expect REJECTED")
        return

    if outcome.intake_error is not None:
        outcome.failures.append(f"unexpected intake error {outcome.intake_error}")
        return
    if outcome.actual_decision not in outcome.expected_decisions:
        outcome.failures.append(
            f"decision {outcome.actual_decision!r} not in {list(outcome.expected_decisions)}"
        )
    actual_codes = set(outcome.actual_reason_codes)
    missing = sorted(expected_codes - actual_codes)
    if missing:
        outcome.failures.append(f"missing reason codes: {', '.join(missing)}")
    canonical_differs = (
        outcome.expected_canonical is not None
        and outcome.actual_canonical != outcome.expected_canonical
    )
    if canonical_differs:
        outcome.failures.append("canonical fields differ from expectation")


async def _load_reference(session: AsyncSession) -> None:
    report = await import_reference_csv(session, REFERENCE_DIR)
    await session.commit()
    if report.errors:
        raise RuntimeError(f"reference data has errors: {report.errors}")


async def _run_document(
    session: AsyncSession,
    descriptor: dict[str, Any],
    document: dict[str, Any],
    builder: Any,
    policy: Policy,
) -> DocumentOutcome:
    expected = document["expected"]
    outcome = DocumentOutcome(
        fixture_id=descriptor["fixture_id"],
        source=descriptor["_source"],
        document=document["document"],
        expected_decisions=tuple(expected["decisions"]),
        expected_reason_codes=tuple(expected["reason_codes"]),
        expected_intake_error=document.get("expected_intake_error"),
        expected_canonical=document.get("expected_canonical"),
    )
    started = time.perf_counter()
    try:
        intake = await receive_invoice(session, builder(), policy)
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
        canonical = CanonicalInvoice.model_validate(extraction.canonical_json)
        outcome.actual_decision = run.decision
        outcome.actual_reason_codes = tuple(
            row.reason_code for row in results if row.reason_code is not None
        )
        outcome.actual_canonical = _canonical_snapshot(canonical)
    except IntakeError as exc:
        outcome.intake_error = exc.reason_code
    finally:
        outcome.duration_ms = (time.perf_counter() - started) * 1000
    _compare(outcome)
    await session.commit()
    return outcome


async def run_fixture_set(
    engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    policy: Policy,
    descriptors: list[dict[str, Any]],
    *,
    builders: dict[str, tuple[Any, ...]],
    document_names: dict[str, tuple[str, ...]],
) -> list[DocumentOutcome]:
    """Run every descriptor in a fresh database and return the outcomes."""
    outcomes: list[DocumentOutcome] = []
    for descriptor in descriptors:
        fixture_id = descriptor["fixture_id"]
        if fixture_id not in builders:
            raise KeyError(f"no PDF builder for fixture {fixture_id!r}")
        group_builders = builders[fixture_id]
        names = document_names[fixture_id]
        documents = descriptor["documents"]
        if len(documents) != len(group_builders) or len(names) != len(group_builders):
            raise ValueError(
                f"{fixture_id!r}: {len(documents)} descriptors, "
                f"{len(group_builders)} builders, {len(names)} names"
            )
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
            await connection.run_sync(Base.metadata.create_all)
        async with session_factory() as session:
            await _load_reference(session)
            for document, name, builder in zip(documents, names, group_builders, strict=True):
                if document["document"] != name:
                    raise ValueError(
                        f"{fixture_id!r}: descriptor {document['document']!r} != {name!r}"
                    )
                outcomes.append(
                    await _run_document(session, descriptor, document, builder, policy)
                )
    return outcomes


def _ratio(numerator: int, denominator: int) -> float:
    return (numerator / denominator) if denominator else 0.0


def compute_metrics(outcomes: list[DocumentOutcome]) -> Metrics:
    """Compute the eight Spec s11 metrics from labelled outcomes."""
    total = len(outcomes)
    if total == 0:
        raise ValueError("no outcomes to score")

    false_approvals = sum(
        1
        for outcome in outcomes
        if outcome.actual_decision == "APPROVED"
        and "APPROVED" not in outcome.expected_decisions
    )

    critical_correct = 0
    critical_total = 0
    po_correct = 0
    po_total = 0
    financial_correct = 0
    financial_total = 0
    for outcome in outcomes:
        if outcome.expected_canonical is None or outcome.actual_canonical is None:
            continue
        for name in CRITICAL_FIELDS:
            critical_total += 1
            if outcome.actual_canonical.get(name) == outcome.expected_canonical.get(name):
                critical_correct += 1
        po_total += 1
        if outcome.actual_canonical.get("po_number") == outcome.expected_canonical.get("po_number"):
            po_correct += 1
        for name in FINANCIAL_FIELDS:
            financial_total += 1
            if outcome.actual_canonical.get(name) == outcome.expected_canonical.get(name):
                financial_correct += 1

    predicted_duplicates = [
        outcome
        for outcome in outcomes
        if set(outcome.actual_reason_codes) & DUPLICATE_CODES
    ]
    expected_duplicates = [
        outcome
        for outcome in outcomes
        if set(outcome.expected_reason_codes) & DUPLICATE_CODES
    ]
    true_positives = sum(
        1
        for outcome in predicted_duplicates
        if set(outcome.expected_reason_codes) & DUPLICATE_CODES
    )

    approved = sum(1 for outcome in outcomes if outcome.actual_decision == "APPROVED")
    review = sum(1 for outcome in outcomes if outcome.actual_decision == "NEEDS_REVIEW")
    average_ms = sum(outcome.duration_ms for outcome in outcomes) / total

    return Metrics(
        total_documents=total,
        false_approval_rate=_ratio(false_approvals, total),
        critical_field_accuracy=_ratio(critical_correct, critical_total),
        po_match_accuracy=_ratio(po_correct, po_total),
        duplicate_precision=_ratio(true_positives, len(predicted_duplicates)),
        duplicate_recall=_ratio(true_positives, len(expected_duplicates)),
        financial_accuracy=_ratio(financial_correct, financial_total),
        auto_approval_rate=_ratio(approved, total),
        review_rate=_ratio(review, total),
        average_processing_ms=average_ms,
    )


def _percent(value: float) -> str:
    return f"{value * 100:.2f}%"


def render_report(outcomes: list[DocumentOutcome], metrics: Metrics) -> str:
    """Render the Markdown metrics report."""
    failed = [outcome for outcome in outcomes if not outcome.passed]
    lines = [
        "# VeriPay Fixture Metrics",
        "",
        "Generated by `python -m scripts.run_fixtures --write-report docs/METRICS.md`.",
        "The run uses an isolated temporary SQLite database and regenerates every PDF.",
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Labelled documents | {metrics.total_documents} |",
        f"| False approval rate | {_percent(metrics.false_approval_rate)} |",
        f"| Critical-field extraction accuracy | {_percent(metrics.critical_field_accuracy)} |",
        f"| PO match accuracy | {_percent(metrics.po_match_accuracy)} |",
        f"| Duplicate precision | {_percent(metrics.duplicate_precision)} |",
        f"| Duplicate recall | {_percent(metrics.duplicate_recall)} |",
        f"| Financial calculation accuracy | {_percent(metrics.financial_accuracy)} |",
        f"| Auto-approval rate | {_percent(metrics.auto_approval_rate)} |",
        f"| Review rate | {_percent(metrics.review_rate)} |",
        f"| Average processing time | {metrics.average_processing_ms:.1f} ms |",
        "",
        "The false approval rate is the primary metric: it counts documents that the system",
        "approved even though the labelled expectation did not allow approval. The target is",
        "**0.00%**, and any false approval makes the fixture run fail.",
        "",
        "## Per-document results",
        "",
        "| Fixture | Document | Expected | Actual | Result |",
        "| --- | --- | --- | --- | --- |",
    ]
    for outcome in outcomes:
        expected = "/".join(outcome.expected_decisions)
        actual = outcome.actual_decision or f"INTAKE:{outcome.intake_error}"
        result = "PASS" if outcome.passed else "FAIL: " + "; ".join(outcome.failures)
        lines.append(
            f"| `{outcome.fixture_id}` | `{outcome.document}` | {expected} | {actual} | {result} |"
        )
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "- The extraction corpus is generated at run time; no binary PDFs are committed.",
            "- OCR-derived documents stay in review because confidence is below the policy",
            "  review band; values that cannot be verified against the OCR text are null,",
            "  not invented.",
            "- Exact duplicate detection is intentionally run after the first copy has been",
            "  reserved, so the duplicate also reports the exhausted balance in its findings.",
            "",
        ]
    )
    if failed:
        lines.append(f"**{len(failed)} fixture(s) failed.**")
    else:
        lines.append("**All fixtures passed.**")
    return "\n".join(lines) + "\n"


def render_console(outcomes: list[DocumentOutcome], metrics: Metrics) -> str:
    lines = [
        f"{'fixture':32} {'document':38} {'expected':16} {'actual':16} result",
    ]
    for outcome in outcomes:
        expected = "/".join(outcome.expected_decisions)
        actual = outcome.actual_decision or f"INTAKE:{outcome.intake_error}"
        result = "PASS" if outcome.passed else "FAIL"
        lines.append(
            f"{outcome.fixture_id:32} {outcome.document:38} {expected:16} {actual:16} {result}"
        )
        if not outcome.passed:
            for failure in outcome.failures:
                lines.append(f"    - {failure}")
    lines.extend(
        [
            "",
            f"documents: {metrics.total_documents}",
            f"false approval rate: {_percent(metrics.false_approval_rate)}",
            f"critical-field accuracy: {_percent(metrics.critical_field_accuracy)}",
            f"PO match accuracy: {_percent(metrics.po_match_accuracy)}",
            f"duplicate precision: {_percent(metrics.duplicate_precision)}",
            f"duplicate recall: {_percent(metrics.duplicate_recall)}",
            f"financial accuracy: {_percent(metrics.financial_accuracy)}",
            f"auto-approval rate: {_percent(metrics.auto_approval_rate)}",
            f"review rate: {_percent(metrics.review_rate)}",
            f"average processing time: {metrics.average_processing_ms:.1f} ms",
        ]
    )
    return "\n".join(lines)


async def run_all(*, report_path: Path | None = None) -> tuple[list[DocumentOutcome], Metrics]:
    """Run the spec fixtures plus the extended corpus."""
    descriptors = [
        *load_descriptors(EXPECTED_DIR, source="spec"),
        *load_descriptors(CORPUS_DIR, source="corpus"),
    ]
    policy = get_active_policy()
    original_storage = settings.storage_dir
    with tempfile.TemporaryDirectory(prefix="veripay-fixtures-") as temp_dir:
        temp = Path(temp_dir)
        settings.storage_dir = str(temp / "var")
        engine = create_async_engine(f"sqlite+aiosqlite:///{temp / 'fixtures.db'}")
        session_factory = async_sessionmaker(
            bind=engine, class_=AsyncSession, expire_on_commit=False
        )
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            outcomes = [
                *await run_fixture_set(
                    engine,
                    session_factory,
                    policy,
                    [d for d in descriptors if d["_source"] == "spec"],
                    builders=fixtures.FIXTURE_BUILDERS,
                    document_names=fixtures.FIXTURE_DOCUMENT_NAMES,
                ),
                *await run_fixture_set(
                    engine,
                    session_factory,
                    policy,
                    [d for d in descriptors if d["_source"] == "corpus"],
                    builders=fixtures.CORPUS_BUILDERS,
                    document_names=fixtures.CORPUS_DOCUMENT_NAMES,
                ),
            ]
        finally:
            await engine.dispose()
            settings.storage_dir = original_storage

    metrics = compute_metrics(outcomes)
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(render_report(outcomes, metrics), encoding="utf-8")
    return outcomes, metrics


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-report", type=Path, default=None)
    args = parser.parse_args(argv)

    outcomes, metrics = asyncio.run(run_all(report_path=args.write_report))
    print(render_console(outcomes, metrics))

    false_approvals = any(
        outcome.actual_decision == "APPROVED" and "APPROVED" not in outcome.expected_decisions
        for outcome in outcomes
    )
    failed = any(not outcome.passed for outcome in outcomes)
    return 1 if failed or false_approvals else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
