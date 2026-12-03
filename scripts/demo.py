"""Generate a showcase of mock invoices and run them end to end.

Usage::

    python -m scripts.demo                 # build var/demo, run, write report
    python -m scripts.demo --serve         # ... and start the reviewer UI

The script is deliberately self-contained:

* it writes a curated set of PDFs to ``<output>/pdfs``;
* it creates an isolated SQLite database and storage directory under
  ``<output>`` so the development database is never touched;
* it loads the reference vendors and purchase orders from ``fixtures/reference``;
* it runs every document through the real intake, queue, OCR, extraction,
  evidence and decision stages;
* it compares the result with the expected decision/reason codes and writes
  ``report.json`` and ``report.md``.

The resulting database is left in place so the reviewer UI can open the cases.
The command to start it is printed at the end (and ``--serve`` starts it).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "var" / "demo"
REFERENCE_DIR = ROOT / "fixtures" / "reference"

SUCCESS_STAGES = (
    "received",
    "typed",
    "text_extracted",
    "fields_extracted",
    "normalised",
    "evidence_gathered",
    "decided",
)


@dataclass(frozen=True)
class Scenario:
    """One showcase document and the outcome it must produce."""

    file_name: str
    title: str
    description: str
    build: Callable[[], bytes]
    expected_decision: str | None
    expected_codes: tuple[str, ...] = ()
    intake_error: str | None = None


@dataclass
class Outcome:
    """What actually happened to one scenario."""

    scenario: Scenario
    invoice_id: str | None = None
    status: str | None = None
    decision: str | None = None
    reason_codes: list[str] = field(default_factory=list)
    findings: list[dict[str, Any]] = field(default_factory=list)
    canonical: dict[str, Any] | None = None
    audit_stages: list[str] = field(default_factory=list)
    intake_error: str | None = None
    original_preserved: bool = False
    rejected_preserved: bool = False
    rejected_audited: bool = False
    duration_ms: float = 0.0
    failures: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.failures


def build_scenarios() -> list[Scenario]:
    """Return the curated documents in processing order."""
    from scripts.demo_invoices import letterhead_invoice, multipage_invoice
    from tests.support import fixtures

    return [
        Scenario(
            "01_clean_text_exact_po.pdf",
            "Clean text, exact PO",
            "Native-text invoice for INV-1042, matched exactly to PO-50021.",
            fixtures.clean_text_exact_po,
            "APPROVED",
            ("ALL_CHECKS_PASSED",),
        ),
        Scenario(
            "02_multipage_invoice.pdf",
            "Two-page invoice",
            "Header on page 1, line items and totals on page 2; PO-AMBIG-A.",
            multipage_invoice,
            "APPROVED",
            ("ALL_CHECKS_PASSED",),
        ),
        Scenario(
            "03_letterhead_invoice.pdf",
            "Different letterhead layout",
            "Right-aligned metadata, dark header band and alternate labels.",
            letterhead_invoice,
            "APPROVED",
            ("ALL_CHECKS_PASSED",),
        ),
        Scenario(
            "04_split_po_a_60000.pdf",
            "Split PO - slice A",
            "Consumes 60,000 of the 100,000 on PO-100000.",
            lambda: fixtures.split_po_invoice(60, 60000),
            "APPROVED",
            ("ALL_CHECKS_PASSED",),
        ),
        Scenario(
            "05_split_po_b_40000.pdf",
            "Split PO - slice B",
            "Consumes the remaining 40,000; the PO is now fully reserved.",
            lambda: fixtures.split_po_invoice(40, 40000),
            "APPROVED",
            ("ALL_CHECKS_PASSED",),
        ),
        Scenario(
            "06_split_po_c_10000.pdf",
            "Split PO - slice C",
            "One slice too many: the balance and quantity are already consumed.",
            lambda: fixtures.split_po_invoice(10, 10000),
            "NEEDS_REVIEW",
            ("PO_EXHAUSTED", "QTY_EXCEEDS_REMAINING"),
        ),
        Scenario(
            "07_duplicate_original.pdf",
            "Duplicate check - original",
            "Clean INV-7001 on PO-11800; it reserves the whole PO.",
            lambda: _duplicate("INV-7001"),
            "APPROVED",
            ("ALL_CHECKS_PASSED",),
        ),
        Scenario(
            "08_duplicate_rescan.pdf",
            "Duplicate check - rescan",
            "The same invoice with the number formatted as 'INV 7001'.",
            lambda: _duplicate("INV 7001"),
            "REJECTED",
            ("DUPLICATE_CONFIRMED",),
        ),
        Scenario(
            "09_scanned_partly_unreadable.pdf",
            "Scanned, partly unreadable",
            "A degraded image-only scan: unreadable values must stay null.",
            fixtures.scanned_partly_unreadable,
            "NEEDS_REVIEW",
            (
                "FIELD_MISSING",
                "FIELD_LOW_CONFIDENCE",
                "PO_NOT_FOUND",
                "VENDOR_UNKNOWN",
            ),
        ),
        Scenario(
            "10_degraded_scan.pdf",
            "Low-resolution scan",
            "OCR finds too little to approve; nothing is invented.",
            fixtures.degraded_scan,
            "NEEDS_REVIEW",
            (
                "FIELD_MISSING",
                "FIELD_LOW_CONFIDENCE",
                "PO_NOT_FOUND",
                "VENDOR_UNKNOWN",
            ),
        ),
        Scenario(
            "11_pending_vendor.pdf",
            "Pending vendor",
            "XYZ Traders is present but not yet approved for payment.",
            fixtures.pending_vendor,
            "NEEDS_REVIEW",
            ("VENDOR_PENDING",),
        ),
        Scenario(
            "12_closed_po.pdf",
            "Closed purchase order",
            "An exact match to PO-CLOSED, which is no longer open.",
            fixtures.closed_po,
            "NEEDS_REVIEW",
            ("PO_NOT_OPEN",),
        ),
        Scenario(
            "13_missing_po.pdf",
            "No purchase order",
            "No PO is cited and none can be inferred.",
            fixtures.missing_po,
            "NEEDS_REVIEW",
            ("PO_NOT_FOUND",),
        ),
        Scenario(
            "14_blocked_vendor.pdf",
            "Blocked vendor",
            "Blocked Components Ltd is blocked in the vendor master.",
            fixtures.blocked_vendor,
            "REJECTED",
            ("VENDOR_BLOCKED", "PO_NOT_FOUND"),
        ),
        Scenario(
            "15_cancelled_po.pdf",
            "Cancelled purchase order",
            "The invoice cites PO-CANCELLED, which belongs to another vendor.",
            fixtures.cancelled_po,
            "REJECTED",
            ("PO_CANCELLED", "VENDOR_PO_MISMATCH"),
        ),
        Scenario(
            "16_credit_note.pdf",
            "Unsupported document type",
            "A credit note is not an invoice and cannot be auto-approved.",
            fixtures.credit_note,
            "NEEDS_REVIEW",
            ("DOC_TYPE_UNSUPPORTED", "PO_AMBIGUOUS"),
        ),
        Scenario(
            "17_corrupt_or_encrypted.pdf",
            "Broken input",
            "Bytes that claim to be a PDF; intake must refuse them.",
            fixtures.corrupt_or_encrypted_pdf,
            None,
            intake_error="INPUT_UNREADABLE_FILE",
        ),
    ]


def _duplicate(invoice_number: str) -> bytes:
    from scripts.demo_invoices import duplicate_invoice

    return duplicate_invoice(invoice_number)


def _configure_environment(output: Path) -> Path:
    """Point the application at the isolated demo database and storage."""
    database_path = output / "veripay_demo.db"
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{database_path}"
    os.environ["STORAGE_DIR"] = str(output / "storage")
    os.environ["TESSDATA_DIR"] = str(ROOT / "tessdata")
    return database_path


def _prepare(output: Path) -> Path:
    """Create directories, clear old demo state and write every PDF."""
    pdf_dir = output / "pdfs"
    for name in ("veripay_demo.db", "veripay_demo.db-wal", "veripay_demo.db-shm"):
        (output / name).unlink(missing_ok=True)
    shutil.rmtree(output / "storage", ignore_errors=True)
    shutil.rmtree(pdf_dir, ignore_errors=True)
    pdf_dir.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)

    for scenario in build_scenarios():
        (pdf_dir / scenario.file_name).write_bytes(scenario.build())
    return pdf_dir


async def _run(output: Path, pdf_dir: Path) -> list[Outcome]:
    """Run every scenario through the real pipeline and collect the results."""
    from sqlalchemy import select

    from app.contracts.invoice import CanonicalInvoice
    from app.db.base import Base
    from app.db.importers import import_reference_csv
    from app.db.models import AuditEvent, DecisionRun, Extraction, ValidationResult
    from app.db.session import AsyncSessionLocal, engine
    from app.pipeline.intake import IntakeError, receive_invoice
    from app.pipeline.runner import run_invoice
    from app.policy.loader import get_active_policy

    scenarios = build_scenarios()
    policy = get_active_policy()

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    outcomes: list[Outcome] = []
    async with AsyncSessionLocal() as session:
        report = await import_reference_csv(session, REFERENCE_DIR)
        await session.commit()
        if report.errors:
            raise RuntimeError(f"reference data has errors: {report.errors}")

        for scenario in scenarios:
            data = (pdf_dir / scenario.file_name).read_bytes()
            outcome = Outcome(scenario=scenario)
            started = time.perf_counter()
            try:
                intake = await receive_invoice(session, data, policy, actor="showcase")
                outcome.original_preserved = intake.file_path.is_file()
                await session.commit()
                await run_invoice(session, intake.invoice_id, policy)
                outcome.invoice_id = intake.invoice_id
                outcome.status = await _invoice_status(session, intake.invoice_id)
            except IntakeError as exc:
                outcome.intake_error = exc.reason_code
                await session.commit()
                if exc.sha256:
                    outcome.rejected_preserved = (
                        output / "storage" / "rejected" / f"{exc.sha256}.pdf"
                    ).is_file()
                    rejected_event = (
                        await session.execute(
                            select(AuditEvent).where(
                                AuditEvent.input_ref == f"sha256:{exc.sha256}",
                                AuditEvent.result == "rejected",
                            )
                        )
                    ).scalar_one_or_none()
                    outcome.rejected_audited = rejected_event is not None
            finally:
                outcome.duration_ms = (time.perf_counter() - started) * 1000

            if outcome.invoice_id is not None:
                extraction = (
                    await session.execute(
                        select(Extraction)
                        .where(Extraction.invoice_id == outcome.invoice_id)
                        .order_by(Extraction.version.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                decision_run = (
                    await session.execute(
                        select(DecisionRun)
                        .where(DecisionRun.invoice_id == outcome.invoice_id)
                        .order_by(DecisionRun.created_at.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if decision_run is not None:
                    outcome.decision = decision_run.decision
                    rows = list(
                        (
                            await session.execute(
                                select(ValidationResult)
                                .where(
                                    ValidationResult.decision_run_id
                                    == decision_run.decision_run_id
                                )
                                .order_by(ValidationResult.rule_id)
                            )
                        )
                        .scalars()
                        .all()
                    )
                    outcome.findings = [
                        {
                            "rule_id": row.rule_id,
                            "status": row.status,
                            "severity": row.severity,
                            "reason_code": row.reason_code,
                            "message": row.message,
                        }
                        for row in rows
                    ]
                    outcome.reason_codes = [
                        row.reason_code for row in rows if row.reason_code is not None
                    ]
                if extraction is not None:
                    canonical = CanonicalInvoice.model_validate(extraction.canonical_json)
                    outcome.canonical = _canonical_snapshot(canonical)
                events = list(
                    (
                        await session.execute(
                            select(AuditEvent)
                            .where(AuditEvent.invoice_id == outcome.invoice_id)
                            .order_by(AuditEvent.sequence)
                        )
                    )
                    .scalars()
                    .all()
                )
                outcome.audit_stages = [event.stage for event in events]

            _check(outcome)
            outcomes.append(outcome)

    await engine.dispose()
    return outcomes


async def _invoice_status(session: Any, invoice_id: str) -> str | None:
    from app.db.repositories import InvoiceRepository

    invoice = await InvoiceRepository(session).get(invoice_id)
    return None if invoice is None else invoice.status


def _canonical_snapshot(invoice: Any) -> dict[str, Any]:
    return {
        "vendor": invoice.vendor.name,
        "invoice_number": invoice.invoice_number,
        "invoice_date": invoice.invoice_date.isoformat() if invoice.invoice_date else None,
        "po_number": invoice.po_number,
        "currency": invoice.currency,
        "subtotal": _amount(invoice.subtotal),
        "tax": _amount(invoice.tax.total) if invoice.tax else None,
        "grand_total": _amount(invoice.grand_total),
        "line_items": len(invoice.line_items),
        "document_type": invoice.document_type,
    }


def _amount(value: Any) -> str | None:
    return None if value is None else str(value)


def _check(outcome: Outcome) -> None:
    """Record human-readable failures against the scenario's expectation."""
    scenario = outcome.scenario
    if scenario.intake_error is not None:
        if outcome.intake_error != scenario.intake_error:
            outcome.failures.append(
                f"intake error {outcome.intake_error!r} != {scenario.intake_error!r}"
            )
        if outcome.invoice_id is not None:
            outcome.failures.append("intake failure created an invoice row")
        if not outcome.rejected_preserved:
            outcome.failures.append("rejected bytes were not preserved under storage/rejected")
        if not outcome.rejected_audited:
            outcome.failures.append("no rejected audit event was recorded")
        return

    if outcome.intake_error is not None:
        outcome.failures.append(f"unexpected intake error {outcome.intake_error}")
        return
    if not outcome.original_preserved:
        outcome.failures.append("the original PDF was not preserved")
    if outcome.decision != scenario.expected_decision:
        outcome.failures.append(
            f"decision {outcome.decision!r} != {scenario.expected_decision!r}"
        )
    missing = sorted(set(scenario.expected_codes) - set(outcome.reason_codes))
    if missing:
        outcome.failures.append(f"missing reason codes: {', '.join(missing)}")
    missing_stages = [
        stage for stage in SUCCESS_STAGES if stage not in outcome.audit_stages
    ]
    if missing_stages:
        outcome.failures.append(f"missing audit stages: {', '.join(missing_stages)}")


def _write_reports(
    output: Path,
    database_path: Path,
    outcomes: list[Outcome],
    *,
    started_at: datetime,
    elapsed_ms: float,
) -> tuple[Path, Path]:
    data = {
        "generated_at": started_at.isoformat(),
        "database": str(database_path),
        "storage": str(output / "storage"),
        "elapsed_ms": round(elapsed_ms, 1),
        "summary": {
            "documents": len(outcomes),
            "passed": sum(1 for outcome in outcomes if outcome.passed),
            "failed": sum(1 for outcome in outcomes if not outcome.passed),
            "decisions": dict(Counter(outcome.decision for outcome in outcomes)),
        },
        "documents": [
            {
                "file": outcome.scenario.file_name,
                "title": outcome.scenario.title,
                "description": outcome.scenario.description,
                "invoice_id": outcome.invoice_id,
                "status": outcome.status,
                "decision": outcome.decision,
                "expected_decision": outcome.scenario.expected_decision,
                "reason_codes": outcome.reason_codes,
                "expected_codes": list(outcome.scenario.expected_codes),
                "intake_error": outcome.intake_error,
                "original_preserved": outcome.original_preserved,
                "rejected_preserved": outcome.rejected_preserved,
                "rejected_audited": outcome.rejected_audited,
                "canonical": outcome.canonical,
                "audit_stages": outcome.audit_stages,
                "findings": outcome.findings,
                "duration_ms": round(outcome.duration_ms, 1),
                "passed": outcome.passed,
                "failures": outcome.failures,
            }
            for outcome in outcomes
        ],
    }
    json_path = output / "report.json"
    json_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    markdown_path = output / "report.md"
    markdown_path.write_text(
        _render_markdown(data, outcomes, started_at=started_at, elapsed_ms=elapsed_ms),
        encoding="utf-8",
    )
    return json_path, markdown_path


def _render_markdown(
    data: dict[str, Any],
    outcomes: list[Outcome],
    *,
    started_at: datetime,
    elapsed_ms: float,
) -> str:
    passed = sum(1 for outcome in outcomes if outcome.passed)
    decisions = Counter(outcome.decision for outcome in outcomes)
    lines = [
        "# VeriPay showcase run",
        "",
        f"Generated {started_at.strftime('%Y-%m-%d %H:%M:%S %Z')} in "
        f"{elapsed_ms / 1000:.1f}s.",
        "",
        "Every document below was generated by `scripts/demo.py`, written as a real PDF, "
        "submitted to intake, and processed by the full pipeline. The system only "
        "recommends and records decisions; it never releases a payment.",
        "",
        "## Summary",
        "",
        f"- **{len(outcomes)}** documents",
        f"- **{passed}** passed their expected decision and reason codes",
        f"- **{len(outcomes) - passed}** failed",
        f"- Decisions: **{decisions.get('APPROVED', 0)} approved**, "
        f"**{decisions.get('NEEDS_REVIEW', 0)} needs review**, "
        f"**{decisions.get('REJECTED', 0)} rejected**",
        f"- Pipeline time: **{elapsed_ms / 1000:.1f}s** "
        f"(average {elapsed_ms / max(len(outcomes), 1):.0f} ms per document)",
        "",
        "## Decisions",
        "",
        "| # | Document | Case | Decision | Reason codes | Result |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for index, outcome in enumerate(outcomes, start=1):
        scenario = outcome.scenario
        decision = outcome.decision or "INTAKE REFUSED"
        codes = ", ".join(f"`{code}`" for code in outcome.reason_codes) or "—"
        if outcome.intake_error:
            codes = f"`{outcome.intake_error}`"
        result = "PASS" if outcome.passed else "FAIL"
        lines.append(
            f"| {index} | `{scenario.file_name}` | {scenario.title} | {decision} | "
            f"{codes} | {result} |"
        )
    lines.append("")

    lines.extend(
        [
            "A PASS requires the expected decision and reason codes. Extra findings are "
            "allowed: one document can reveal more than one issue, and the table shows "
            "everything the engine recorded.",
            "",
        ]
    )

    if any(not outcome.passed for outcome in outcomes):
        lines.extend(["## Failures", ""])
        for outcome in outcomes:
            if outcome.passed:
                continue
            lines.append(f"- `{outcome.scenario.file_name}`: {'; '.join(outcome.failures)}")
        lines.append("")

    lines.extend(
        [
            "## Extracted fields",
            "",
            "The values below come from the persisted canonical invoice, after "
            "source verification and normalisation. A dash means the document did "
            "not state the value; it was not invented.",
            "",
            "| Document | Vendor | Invoice no. | Date | PO | Total | Lines |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for outcome in outcomes:
        canonical = outcome.canonical or {}
        lines.append(
            "| {file} | {vendor} | {number} | {date} | {po} | {total} | {items} |".format(
                file=f"`{outcome.scenario.file_name}`",
                vendor=canonical.get("vendor") or "—",
                number=canonical.get("invoice_number") or "—",
                date=canonical.get("invoice_date") or "—",
                po=canonical.get("po_number") or "—",
                total=canonical.get("grand_total") or "—",
                items=canonical.get("line_items", "—"),
            )
        )
    lines.append("")

    lines.extend(["## Audit trails", ""])
    for outcome in outcomes:
        if outcome.invoice_id is None:
            preserved = "preserved" if outcome.rejected_preserved else "not preserved"
            audited = (
                "an audit event was written"
                if outcome.rejected_audited
                else "no audit event was written"
            )
            lines.append(
                f"- **{outcome.scenario.title}**: refused at intake with "
                f"`{outcome.intake_error}`; no invoice row was created, the original was "
                f"{preserved}, and {audited}."
            )
            continue
        stages = " → ".join(outcome.audit_stages)
        lines.append(
            f"- **{outcome.scenario.title}** (`{outcome.invoice_id}`): {stages}"
        )
    lines.append("")

    lines.extend(
        [
            "## Open the cases in the reviewer UI",
            "",
            "```bash",
            f"DATABASE_URL=sqlite+aiosqlite:///{data['database']} \\",
            f"STORAGE_DIR={data['storage']} \\",
            "uvicorn app.api.main:app --port 8000",
            "```",
            "",
            "Then open `http://localhost:8000/login` and sign in with the reviewer "
            "token configured in `AUTH_TOKENS` (the default is `reviewer` / "
            "`reviewer-token`). The queue at `/review` lists every case above; each "
            "card links to its findings, extracted fields, financial analysis, PO "
            "candidates and audit trail.",
            "",
            "To rerun from scratch:",
            "",
            "```bash",
            "python -m scripts.demo --serve",
            "```",
            "",
            "The machine-readable result lives beside this report as `report.json`.",
            "",
        ]
    )
    return "\n".join(lines)


def _check_tools() -> str | None:
    """Return an actionable message when OCR prerequisites are missing."""
    if shutil.which("tesseract") is None:
        return (
            "The 'tesseract' binary is not on PATH. Install Tesseract 5.x before "
            "running the showcase (scanned documents need OCR)."
        )
    if not (ROOT / "tessdata" / "eng.traineddata").is_file():
        return (
            "tessdata/eng.traineddata is missing. Run "
            "`python -m scripts.fetch_tessdata` and try again."
        )
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"directory for PDFs, database, storage and reports (default: {DEFAULT_OUTPUT})",
    )
    parser.add_argument(
        "--serve",
        action="store_true",
        help="start the reviewer UI after the run (blocks until Ctrl+C)",
    )
    parser.add_argument("--port", type=int, default=8000, help="port for --serve")
    args = parser.parse_args(argv)

    problem = _check_tools()
    if problem is not None:
        print(problem, file=sys.stderr)
        return 2

    output = args.output.resolve()
    database_path = _configure_environment(output)
    started_at = datetime.now(timezone.utc)
    pdf_dir = _prepare(output)

    print(f"Mock PDFs: {pdf_dir}")
    print(f"Database:  {database_path}")
    print("Running the pipeline (OCR for scanned documents)...")
    started = time.perf_counter()
    outcomes = asyncio.run(_run(output, pdf_dir))
    elapsed_ms = (time.perf_counter() - started) * 1000

    json_path, markdown_path = _write_reports(
        output,
        database_path,
        outcomes,
        started_at=started_at,
        elapsed_ms=elapsed_ms,
    )

    print()
    print(f"{'DOCUMENT':44} {'DECISION':14} RESULT")
    for outcome in outcomes:
        decision = outcome.decision or "INTAKE REFUSED"
        result = "PASS" if outcome.passed else "FAIL"
        print(f"{outcome.scenario.file_name:44} {decision:14} {result}")
    passed = sum(1 for outcome in outcomes if outcome.passed)
    print()
    print(
        f"{passed}/{len(outcomes)} documents matched their expected outcome "
        f"in {elapsed_ms / 1000:.1f}s"
    )
    print(f"Report: {markdown_path}")
    print(f"JSON:   {json_path}")

    if args.serve:
        print()
        print(f"Starting reviewer UI on http://localhost:{args.port}/login ...")
        env = os.environ.copy()
        try:
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "app.api.main:app",
                    "--port",
                    str(args.port),
                ],
                cwd=ROOT,
                env=env,
                check=False,
            )
        except KeyboardInterrupt:
            pass
    else:
        print()
        print("Open the cases with:")
        print(
            f"  DATABASE_URL=sqlite+aiosqlite:///{database_path} "
            f"STORAGE_DIR={output / 'storage'} uvicorn app.api.main:app --port {args.port}"
        )

    return 0 if all(outcome.passed for outcome in outcomes) else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
