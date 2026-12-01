"""Persist a decision run and its reservations.

This is the single write path for decisions. The pipeline stages and every
review re-run go through :func:`record_decision`, so a human correction is
evaluated, reserved and audited exactly like a machine extraction (hard rule 8).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.evidence import Evidence
from app.contracts.invoice import CanonicalInvoice
from app.db.models import DecisionRun, Extraction, Invoice, ValidationResult
from app.db.repositories import AuditRepository, InvoiceRepository
from app.decision import decide
from app.decision.explanation import attach_explanation
from app.decision.result import DecisionResult
from app.evidence.gather import EvidenceBundle, build_evidence
from app.evidence.reservations import release_for_invoice, reserve
from app.policy.schema import Policy


@dataclass(frozen=True)
class DecisionRecord:
    """The persisted outcome of one decision run."""

    run: DecisionRun
    result: DecisionResult
    evidence: Evidence
    canonical: CanonicalInvoice
    extraction: Extraction


async def record_decision(
    session: AsyncSession,
    invoice: Invoice,
    bundle: EvidenceBundle,
    policy: Policy,
    *,
    actor: str = "system",
    audit_stage: str = "decided",
    audit_detail: dict[str, Any] | None = None,
) -> DecisionRecord:
    """Run the pure engine, persist its output and update the reservation ledger."""
    canonical = bundle.canonical
    evidence = bundle.evidence
    extraction = bundle.extraction

    result = decide(canonical, evidence, policy)
    attach_explanation(result, canonical, evidence)

    # A re-run must not stack reservations on top of the previous decision.
    await release_for_invoice(session, invoice.invoice_id, reason="re-evaluated")

    if evidence.po.selected_po and canonical.grand_total is not None:
        state = (
            "active"
            if result.decision == "APPROVED"
            else "provisional"
            if result.decision == "NEEDS_REVIEW"
            else None
        )
        if state == "provisional" and not policy.reservations.provisional_for_review:
            state = None
        if state in ("active", "provisional"):
            invoice_qty = sum(
                (line.quantity or Decimal(0) for line in canonical.line_items), Decimal(0)
            )
            await reserve(
                session,
                po_number=evidence.po.selected_po,
                invoice_id=invoice.invoice_id,
                amount=canonical.grand_total,
                qty=invoice_qty if invoice_qty > 0 else None,
                state=state,
                policy=policy,
                reason=result.decision,
            )

    run = DecisionRun(
        invoice_id=invoice.invoice_id,
        extraction_id=extraction.extraction_id,
        policy_version=policy.policy_version,
        decision=result.decision,
        explanation_text=result.explanation,
        evidence_json=evidence.to_dict(),
    )
    session.add(run)
    await session.flush()

    for finding in result.findings:
        session.add(
            ValidationResult(
                invoice_id=invoice.invoice_id,
                decision_run_id=run.decision_run_id,
                rule_id=finding.rule_id,
                status=finding.status,
                severity=finding.severity,
                reason_code=finding.reason_code,
                inputs_json=finding.inputs,
                message=finding.message,
            )
        )
    await session.flush()

    await InvoiceRepository(session).update_status(invoice, "decided")

    detail: dict[str, Any] = {
        "extraction_id": extraction.extraction_id,
        "decision_run_id": run.decision_run_id,
        "decision": result.decision,
        "findings": len(result.findings),
    }
    if audit_detail:
        detail.update(audit_detail)
    await AuditRepository(session).append(
        invoice_id=invoice.invoice_id,
        stage=audit_stage,
        actor=actor,
        input_ref=extraction.extraction_id,
        result=result.decision,
        detail=detail,
    )
    return DecisionRecord(
        run=run,
        result=result,
        evidence=evidence,
        canonical=canonical,
        extraction=extraction,
    )


async def rerun_decision(
    session: AsyncSession,
    invoice: Invoice,
    policy: Policy,
    *,
    actor: str,
    audit_stage: str = "decided",
    audit_detail: dict[str, Any] | None = None,
) -> DecisionRecord:
    """Re-gather evidence for the current extraction and record a new decision."""
    bundle = await build_evidence(session, invoice, policy)
    return await record_decision(
        session,
        invoice,
        bundle,
        policy,
        actor=actor,
        audit_stage=audit_stage,
        audit_detail=audit_detail,
    )


__all__ = ["DecisionRecord", "record_decision", "rerun_decision"]
