"""SQLAlchemy 2.x ORM models for VeriPay (Spec sections 8.1-8.3)."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.contracts.statuses import INVOICE_STATUSES
from app.db.base import Base


def _uuid_str() -> str:
    return str(uuid.uuid4())


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Vendor(Base):
    """Master vendor record."""

    __tablename__ = "vendors"

    vendor_id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid_str)
    legal_name: Mapped[str] = mapped_column(String, nullable=False)
    tax_id: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    allowed_currencies: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    payment_terms: Mapped[str | None] = mapped_column(String, nullable=True)
    bank_account_hash: Mapped[str | None] = mapped_column(String, nullable=True)

    def __repr__(self) -> str:
        return f"<Vendor(vendor_id={self.vendor_id!r}, status={self.status!r})>"


class VendorAlias(Base):
    """Normalised vendor name alias mapping to a vendor record."""

    __tablename__ = "vendor_aliases"

    alias_id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid_str)
    vendor_id: Mapped[str] = mapped_column(
        String, ForeignKey("vendors.vendor_id"), nullable=False, index=True
    )
    alias_normalised: Mapped[str] = mapped_column(String, unique=True, index=True, nullable=False)

    def __repr__(self) -> str:
        return f"<VendorAlias(alias_id={self.alias_id!r}, vendor_id={self.vendor_id!r})>"


class PurchaseOrder(Base):
    """Purchase order header."""

    __tablename__ = "purchase_orders"

    po_number: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid_str)
    vendor_id: Mapped[str] = mapped_column(
        String, ForeignKey("vendors.vendor_id"), nullable=False, index=True
    )
    po_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    currency: Mapped[str] = mapped_column(String, nullable=False)
    tax_basis: Mapped[str] = mapped_column(String, nullable=False)
    total_value: Mapped[Decimal] = mapped_column(Numeric(15, 4), nullable=False)

    def __repr__(self) -> str:
        return f"<PurchaseOrder(po_number={self.po_number!r}, status={self.status!r})>"


class POLine(Base):
    """Purchase order line item."""

    __tablename__ = "po_lines"

    po_line_id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid_str)
    po_number: Mapped[str] = mapped_column(
        String, ForeignKey("purchase_orders.po_number"), nullable=False, index=True
    )
    sku: Mapped[str | None] = mapped_column(String, nullable=True)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    ordered_qty: Mapped[Decimal] = mapped_column(Numeric(15, 4), nullable=False)
    unit: Mapped[str | None] = mapped_column(String, nullable=True)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(15, 4), nullable=False)
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(7, 4), nullable=False)

    def __repr__(self) -> str:
        return f"<POLine(po_line_id={self.po_line_id!r}, po_number={self.po_number!r})>"


class Invoice(Base):
    """Uploaded invoice tracking record."""

    __tablename__ = "invoices"
    __table_args__ = (
        CheckConstraint(
            "status IN (" + ", ".join(f"'{status}'" for status in sorted(INVOICE_STATUSES)) + ")",
            name="ck_invoices_status",
        ),
    )

    invoice_id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid_str)
    file_path: Mapped[str] = mapped_column(String, nullable=False)
    file_sha256: Mapped[str] = mapped_column(String, nullable=False, index=True, unique=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    pdf_type: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    current_extraction_id: Mapped[str | None] = mapped_column(String, nullable=True)

    def __repr__(self) -> str:
        return f"<Invoice(invoice_id={self.invoice_id!r}, status={self.status!r})>"


class Extraction(Base):
    """Immutable versioned canonical extraction for an invoice."""

    __tablename__ = "extractions"
    __table_args__ = (
        UniqueConstraint("invoice_id", "version", name="uq_extractions_invoice_version"),
    )

    extraction_id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid_str)
    invoice_id: Mapped[str] = mapped_column(
        String, ForeignKey("invoices.invoice_id"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(String, nullable=False)
    canonical_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)

    def __repr__(self) -> str:
        return (
            f"<Extraction(extraction_id={self.extraction_id!r}, "
            f"invoice_id={self.invoice_id!r}, version={self.version!r})>"
        )


class FieldEvidence(Base):
    """Per-field provenance, confidence, and source-verification evidence."""

    __tablename__ = "field_evidence"

    evidence_id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid_str)
    extraction_id: Mapped[str] = mapped_column(
        String, ForeignKey("extractions.extraction_id"), nullable=False, index=True
    )
    field_path: Mapped[str] = mapped_column(String, nullable=False)
    raw_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    normalised_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False)
    page: Mapped[int] = mapped_column(Integer, nullable=False)
    bbox: Mapped[list[float]] = mapped_column(JSON, nullable=False)
    method: Mapped[str] = mapped_column(String, nullable=False)
    source_verified: Mapped[bool] = mapped_column(Boolean, nullable=False)

    def __repr__(self) -> str:
        return f"<FieldEvidence(evidence_id={self.evidence_id!r}, field_path={self.field_path!r})>"


class InvoiceLine(Base):
    """Extracted line item associated with an extraction version."""

    __tablename__ = "invoice_lines"

    line_id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid_str)
    extraction_id: Mapped[str] = mapped_column(
        String, ForeignKey("extractions.extraction_id"), nullable=False, index=True
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    sku: Mapped[str | None] = mapped_column(String, nullable=True)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    qty: Mapped[Decimal | None] = mapped_column(Numeric(15, 4), nullable=True)
    unit: Mapped[str | None] = mapped_column(String, nullable=True)
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(15, 4), nullable=True)
    tax_rate: Mapped[Decimal | None] = mapped_column(Numeric(7, 4), nullable=True)
    tax_amount: Mapped[Decimal | None] = mapped_column(Numeric(15, 4), nullable=True)
    line_total: Mapped[Decimal | None] = mapped_column(Numeric(15, 4), nullable=True)

    def __repr__(self) -> str:
        return (
            f"<InvoiceLine(line_id={self.line_id!r}, "
            f"extraction_id={self.extraction_id!r}, line_no={self.line_no!r})>"
        )


class POCandidate(Base):
    """Ranked PO candidate match evaluated for an invoice extraction."""

    __tablename__ = "po_candidates"

    candidate_id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid_str)
    invoice_id: Mapped[str] = mapped_column(
        String, ForeignKey("invoices.invoice_id"), nullable=False, index=True
    )
    extraction_id: Mapped[str] = mapped_column(
        String, ForeignKey("extractions.extraction_id"), nullable=False, index=True
    )
    po_number: Mapped[str] = mapped_column(
        String, ForeignKey("purchase_orders.po_number"), nullable=False, index=True
    )
    score: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False)
    score_breakdown_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    selected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    selection_basis: Mapped[str] = mapped_column(String, nullable=False)

    def __repr__(self) -> str:
        return (
            f"<POCandidate(candidate_id={self.candidate_id!r}, "
            f"po_number={self.po_number!r}, rank={self.rank!r})>"
        )


class POReservation(Base):
    """Reservation ledger entry against a purchase order or PO line."""

    __tablename__ = "po_reservations"

    reservation_id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid_str)
    po_number: Mapped[str] = mapped_column(
        String, ForeignKey("purchase_orders.po_number"), nullable=False, index=True
    )
    po_line_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("po_lines.po_line_id"), nullable=True, index=True
    )
    invoice_id: Mapped[str] = mapped_column(
        String, ForeignKey("invoices.invoice_id"), nullable=False, index=True
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(15, 4), nullable=False)
    qty: Mapped[Decimal | None] = mapped_column(Numeric(15, 4), nullable=True)
    state: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:
        return (
            f"<POReservation(reservation_id={self.reservation_id!r}, "
            f"po_number={self.po_number!r}, state={self.state!r})>"
        )


class DecisionRun(Base):
    """Recorded output of a deterministic decision engine run."""

    __tablename__ = "decision_runs"

    decision_run_id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid_str)
    invoice_id: Mapped[str] = mapped_column(
        String, ForeignKey("invoices.invoice_id"), nullable=False, index=True
    )
    extraction_id: Mapped[str] = mapped_column(
        String, ForeignKey("extractions.extraction_id"), nullable=False, index=True
    )
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    decision: Mapped[str] = mapped_column(String, nullable=False)
    explanation_text: Mapped[str] = mapped_column(Text, nullable=False)
    # Exact evidence snapshot used for this run, so review can show the vendor,
    # duplicate and balance facts without re-deriving them.
    evidence_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    def __repr__(self) -> str:
        return (
            f"<DecisionRun(decision_run_id={self.decision_run_id!r}, "
            f"invoice_id={self.invoice_id!r}, decision={self.decision!r})>"
        )


class ValidationResult(Base):
    """Individual rule finding emitted by a decision run."""

    __tablename__ = "validation_results"

    result_id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid_str)
    invoice_id: Mapped[str] = mapped_column(
        String, ForeignKey("invoices.invoice_id"), nullable=False, index=True
    )
    decision_run_id: Mapped[str] = mapped_column(
        String, ForeignKey("decision_runs.decision_run_id"), nullable=False, index=True
    )
    rule_id: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    severity: Mapped[str | None] = mapped_column(String, nullable=True)
    reason_code: Mapped[str | None] = mapped_column(String, nullable=True)
    inputs_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:
        return (
            f"<ValidationResult(result_id={self.result_id!r}, "
            f"rule_id={self.rule_id!r}, status={self.status!r})>"
        )


class ReviewAction(Base):
    """Human reviewer action recorded against an invoice."""

    __tablename__ = "review_actions"

    action_id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid_str)
    invoice_id: Mapped[str] = mapped_column(
        String, ForeignKey("invoices.invoice_id"), nullable=False, index=True
    )
    reviewer_id: Mapped[str] = mapped_column(String, nullable=False)
    action: Mapped[str] = mapped_column(String, nullable=False)
    before_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    after_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )

    def __repr__(self) -> str:
        return (
            f"<ReviewAction(action_id={self.action_id!r}, "
            f"invoice_id={self.invoice_id!r}, action={self.action!r})>"
        )


class AuditEvent(Base):
    """Append-only audit trail entry for pipeline stages and human actions."""

    __tablename__ = "audit_events"

    event_id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid_str)
    # Intentionally nullable without FK so intake failures without an invoice row can be logged.
    invoice_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)
    stage: Mapped[str] = mapped_column(String, nullable=False)
    actor: Mapped[str] = mapped_column(String, nullable=False)
    input_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    result: Mapped[str | None] = mapped_column(String, nullable=True)
    detail_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    def __repr__(self) -> str:
        return (
            f"<AuditEvent(event_id={self.event_id!r}, "
            f"stage={self.stage!r}, result={self.result!r})>"
        )


class PipelineJob(Base):
    """DB-backed queue entry for one invoice pipeline stage."""

    __tablename__ = "pipeline_jobs"
    __table_args__ = (
        UniqueConstraint("invoice_id", "stage", name="uq_pipeline_jobs_invoice_stage"),
    )

    job_id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid_str)
    invoice_id: Mapped[str] = mapped_column(
        String, ForeignKey("invoices.invoice_id"), nullable=False, index=True
    )
    stage: Mapped[str] = mapped_column(String, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String, nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return (
            f"<PipelineJob(job_id={self.job_id!r}, invoice_id={self.invoice_id!r}, "
            f"stage={self.stage!r}, status={self.status!r})>"
        )


class DocumentPage(Base):
    """Persisted text and geometry for one page of an invoice PDF."""

    __tablename__ = "document_pages"
    __table_args__ = (
        UniqueConstraint("invoice_id", "page_number", name="uq_document_pages_invoice_page"),
    )

    page_id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid_str)
    invoice_id: Mapped[str] = mapped_column(
        String, ForeignKey("invoices.invoice_id"), nullable=False, index=True
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    pdf_type: Mapped[str] = mapped_column(String, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    words_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    width: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    height: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    method: Mapped[str] = mapped_column(String, nullable=False)

    def __repr__(self) -> str:
        return (
            f"<DocumentPage(page_id={self.page_id!r}, invoice_id={self.invoice_id!r}, "
            f"page_number={self.page_number!r})>"
        )


class PolicyVersion(Base):
    """Versioned snapshot of policy.yaml persisted in the database."""

    __tablename__ = "policy_versions"

    policy_version: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    content_yaml: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now
    )
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)

    def __repr__(self) -> str:
        return f"<PolicyVersion(policy_version={self.policy_version!r})>"


__all__ = [
    "AuditEvent",
    "DecisionRun",
    "DocumentPage",
    "Extraction",
    "FieldEvidence",
    "Invoice",
    "InvoiceLine",
    "POCandidate",
    "POLine",
    "POReservation",
    "PipelineJob",
    "PolicyVersion",
    "PurchaseOrder",
    "ReviewAction",
    "ValidationResult",
    "Vendor",
    "VendorAlias",
]
