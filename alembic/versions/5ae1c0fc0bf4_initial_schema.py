"""initial schema

Revision ID: 5ae1c0fc0bf4
Revises:
Create Date: 2026-11-28 20:16:44.079476

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5ae1c0fc0bf4"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "audit_events",
        sa.Column("event_id", sa.String(), nullable=False),
        sa.Column("invoice_id", sa.String(), nullable=True),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stage", sa.String(), nullable=False),
        sa.Column("actor", sa.String(), nullable=False),
        sa.Column("input_ref", sa.String(), nullable=True),
        sa.Column("result", sa.String(), nullable=True),
        sa.Column("detail_json", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("event_id"),
    )
    with op.batch_alter_table("audit_events", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_audit_events_invoice_id"),
            ["invoice_id"],
            unique=False,
        )

    op.create_table(
        "invoices",
        sa.Column("invoice_id", sa.String(), nullable=False),
        sa.Column("file_path", sa.String(), nullable=False),
        sa.Column("file_sha256", sa.String(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("pdf_type", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("current_extraction_id", sa.String(), nullable=True),
        sa.CheckConstraint(
            "status IN ('approved', 'decided', 'evidence_gathered', "
            "'fields_extracted', 'in_review', 'normalised', 'received', "
            "'rejected', 'resolved', 'text_extracted', 'typed')",
            name="ck_invoices_status",
        ),
        sa.PrimaryKeyConstraint("invoice_id"),
    )
    with op.batch_alter_table("invoices", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_invoices_file_sha256"),
            ["file_sha256"],
            unique=False,
        )

    op.create_table(
        "policy_versions",
        sa.Column("policy_version", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("content_yaml", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("policy_version"),
    )
    op.create_table(
        "vendors",
        sa.Column("vendor_id", sa.String(), nullable=False),
        sa.Column("legal_name", sa.String(), nullable=False),
        sa.Column("tax_id", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("allowed_currencies", sa.JSON(), nullable=False),
        sa.Column("payment_terms", sa.String(), nullable=True),
        sa.Column("bank_account_hash", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("vendor_id"),
    )
    op.create_table(
        "extractions",
        sa.Column("extraction_id", sa.String(), nullable=False),
        sa.Column("invoice_id", sa.String(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("canonical_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(["invoice_id"], ["invoices.invoice_id"]),
        sa.PrimaryKeyConstraint("extraction_id"),
        sa.UniqueConstraint("invoice_id", "version", name="uq_extractions_invoice_version"),
    )
    with op.batch_alter_table("extractions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_extractions_invoice_id"),
            ["invoice_id"],
            unique=False,
        )

    op.create_table(
        "purchase_orders",
        sa.Column("po_number", sa.String(), nullable=False),
        sa.Column("vendor_id", sa.String(), nullable=False),
        sa.Column("po_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("currency", sa.String(), nullable=False),
        sa.Column("tax_basis", sa.String(), nullable=False),
        sa.Column("total_value", sa.Numeric(precision=15, scale=4), nullable=False),
        sa.ForeignKeyConstraint(["vendor_id"], ["vendors.vendor_id"]),
        sa.PrimaryKeyConstraint("po_number"),
    )
    with op.batch_alter_table("purchase_orders", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_purchase_orders_vendor_id"),
            ["vendor_id"],
            unique=False,
        )

    op.create_table(
        "review_actions",
        sa.Column("action_id", sa.String(), nullable=False),
        sa.Column("invoice_id", sa.String(), nullable=False),
        sa.Column("reviewer_id", sa.String(), nullable=False),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("before_json", sa.JSON(), nullable=True),
        sa.Column("after_json", sa.JSON(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["invoice_id"], ["invoices.invoice_id"]),
        sa.PrimaryKeyConstraint("action_id"),
    )
    with op.batch_alter_table("review_actions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_review_actions_invoice_id"),
            ["invoice_id"],
            unique=False,
        )

    op.create_table(
        "vendor_aliases",
        sa.Column("alias_id", sa.String(), nullable=False),
        sa.Column("vendor_id", sa.String(), nullable=False),
        sa.Column("alias_normalised", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(["vendor_id"], ["vendors.vendor_id"]),
        sa.PrimaryKeyConstraint("alias_id"),
    )
    with op.batch_alter_table("vendor_aliases", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_vendor_aliases_alias_normalised"),
            ["alias_normalised"],
            unique=True,
        )
        batch_op.create_index(
            batch_op.f("ix_vendor_aliases_vendor_id"),
            ["vendor_id"],
            unique=False,
        )

    op.create_table(
        "decision_runs",
        sa.Column("decision_run_id", sa.String(), nullable=False),
        sa.Column("invoice_id", sa.String(), nullable=False),
        sa.Column("extraction_id", sa.String(), nullable=False),
        sa.Column("policy_version", sa.Integer(), nullable=False),
        sa.Column("decision", sa.String(), nullable=False),
        sa.Column("explanation_text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["extraction_id"], ["extractions.extraction_id"]),
        sa.ForeignKeyConstraint(["invoice_id"], ["invoices.invoice_id"]),
        sa.PrimaryKeyConstraint("decision_run_id"),
    )
    with op.batch_alter_table("decision_runs", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_decision_runs_extraction_id"),
            ["extraction_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_decision_runs_invoice_id"),
            ["invoice_id"],
            unique=False,
        )

    op.create_table(
        "field_evidence",
        sa.Column("evidence_id", sa.String(), nullable=False),
        sa.Column("extraction_id", sa.String(), nullable=False),
        sa.Column("field_path", sa.String(), nullable=False),
        sa.Column("raw_value", sa.Text(), nullable=True),
        sa.Column("normalised_value", sa.Text(), nullable=True),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=False),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column("bbox", sa.JSON(), nullable=False),
        sa.Column("method", sa.String(), nullable=False),
        sa.Column("source_verified", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["extraction_id"], ["extractions.extraction_id"]),
        sa.PrimaryKeyConstraint("evidence_id"),
    )
    with op.batch_alter_table("field_evidence", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_field_evidence_extraction_id"),
            ["extraction_id"],
            unique=False,
        )

    op.create_table(
        "invoice_lines",
        sa.Column("line_id", sa.String(), nullable=False),
        sa.Column("extraction_id", sa.String(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("sku", sa.String(), nullable=True),
        sa.Column("description", sa.String(), nullable=True),
        sa.Column("qty", sa.Numeric(precision=15, scale=4), nullable=True),
        sa.Column("unit", sa.String(), nullable=True),
        sa.Column("unit_price", sa.Numeric(precision=15, scale=4), nullable=True),
        sa.Column("tax_rate", sa.Numeric(precision=7, scale=4), nullable=True),
        sa.Column("tax_amount", sa.Numeric(precision=15, scale=4), nullable=True),
        sa.Column("line_total", sa.Numeric(precision=15, scale=4), nullable=True),
        sa.ForeignKeyConstraint(["extraction_id"], ["extractions.extraction_id"]),
        sa.PrimaryKeyConstraint("line_id"),
    )
    with op.batch_alter_table("invoice_lines", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_invoice_lines_extraction_id"),
            ["extraction_id"],
            unique=False,
        )

    op.create_table(
        "po_candidates",
        sa.Column("candidate_id", sa.String(), nullable=False),
        sa.Column("invoice_id", sa.String(), nullable=False),
        sa.Column("extraction_id", sa.String(), nullable=False),
        sa.Column("po_number", sa.String(), nullable=False),
        sa.Column("score", sa.Numeric(precision=5, scale=4), nullable=False),
        sa.Column("score_breakdown_json", sa.JSON(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("selected", sa.Boolean(), nullable=False),
        sa.Column("selection_basis", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(["extraction_id"], ["extractions.extraction_id"]),
        sa.ForeignKeyConstraint(["invoice_id"], ["invoices.invoice_id"]),
        sa.ForeignKeyConstraint(["po_number"], ["purchase_orders.po_number"]),
        sa.PrimaryKeyConstraint("candidate_id"),
    )
    with op.batch_alter_table("po_candidates", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_po_candidates_extraction_id"),
            ["extraction_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_po_candidates_invoice_id"),
            ["invoice_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_po_candidates_po_number"),
            ["po_number"],
            unique=False,
        )

    op.create_table(
        "po_lines",
        sa.Column("po_line_id", sa.String(), nullable=False),
        sa.Column("po_number", sa.String(), nullable=False),
        sa.Column("sku", sa.String(), nullable=True),
        sa.Column("description", sa.String(), nullable=True),
        sa.Column("ordered_qty", sa.Numeric(precision=15, scale=4), nullable=False),
        sa.Column("unit", sa.String(), nullable=True),
        sa.Column("unit_price", sa.Numeric(precision=15, scale=4), nullable=False),
        sa.Column("tax_rate", sa.Numeric(precision=7, scale=4), nullable=False),
        sa.ForeignKeyConstraint(["po_number"], ["purchase_orders.po_number"]),
        sa.PrimaryKeyConstraint("po_line_id"),
    )
    with op.batch_alter_table("po_lines", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_po_lines_po_number"),
            ["po_number"],
            unique=False,
        )

    op.create_table(
        "po_reservations",
        sa.Column("reservation_id", sa.String(), nullable=False),
        sa.Column("po_number", sa.String(), nullable=False),
        sa.Column("po_line_id", sa.String(), nullable=True),
        sa.Column("invoice_id", sa.String(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=15, scale=4), nullable=False),
        sa.Column("qty", sa.Numeric(precision=15, scale=4), nullable=True),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["invoice_id"], ["invoices.invoice_id"]),
        sa.ForeignKeyConstraint(["po_line_id"], ["po_lines.po_line_id"]),
        sa.ForeignKeyConstraint(["po_number"], ["purchase_orders.po_number"]),
        sa.PrimaryKeyConstraint("reservation_id"),
    )
    with op.batch_alter_table("po_reservations", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_po_reservations_invoice_id"),
            ["invoice_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_po_reservations_po_line_id"),
            ["po_line_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_po_reservations_po_number"),
            ["po_number"],
            unique=False,
        )

    op.create_table(
        "validation_results",
        sa.Column("result_id", sa.String(), nullable=False),
        sa.Column("invoice_id", sa.String(), nullable=False),
        sa.Column("decision_run_id", sa.String(), nullable=False),
        sa.Column("rule_id", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("severity", sa.String(), nullable=True),
        sa.Column("reason_code", sa.String(), nullable=True),
        sa.Column("inputs_json", sa.JSON(), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["decision_run_id"], ["decision_runs.decision_run_id"]),
        sa.ForeignKeyConstraint(["invoice_id"], ["invoices.invoice_id"]),
        sa.PrimaryKeyConstraint("result_id"),
    )
    with op.batch_alter_table("validation_results", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_validation_results_decision_run_id"),
            ["decision_run_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_validation_results_invoice_id"),
            ["invoice_id"],
            unique=False,
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("validation_results", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_validation_results_invoice_id"))
        batch_op.drop_index(batch_op.f("ix_validation_results_decision_run_id"))

    op.drop_table("validation_results")
    with op.batch_alter_table("po_reservations", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_po_reservations_po_number"))
        batch_op.drop_index(batch_op.f("ix_po_reservations_po_line_id"))
        batch_op.drop_index(batch_op.f("ix_po_reservations_invoice_id"))

    op.drop_table("po_reservations")
    with op.batch_alter_table("po_lines", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_po_lines_po_number"))

    op.drop_table("po_lines")
    with op.batch_alter_table("po_candidates", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_po_candidates_po_number"))
        batch_op.drop_index(batch_op.f("ix_po_candidates_invoice_id"))
        batch_op.drop_index(batch_op.f("ix_po_candidates_extraction_id"))

    op.drop_table("po_candidates")
    with op.batch_alter_table("invoice_lines", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_invoice_lines_extraction_id"))

    op.drop_table("invoice_lines")
    with op.batch_alter_table("field_evidence", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_field_evidence_extraction_id"))

    op.drop_table("field_evidence")
    with op.batch_alter_table("decision_runs", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_decision_runs_invoice_id"))
        batch_op.drop_index(batch_op.f("ix_decision_runs_extraction_id"))

    op.drop_table("decision_runs")
    with op.batch_alter_table("vendor_aliases", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_vendor_aliases_vendor_id"))
        batch_op.drop_index(batch_op.f("ix_vendor_aliases_alias_normalised"))

    op.drop_table("vendor_aliases")
    with op.batch_alter_table("review_actions", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_review_actions_invoice_id"))

    op.drop_table("review_actions")
    with op.batch_alter_table("purchase_orders", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_purchase_orders_vendor_id"))

    op.drop_table("purchase_orders")
    with op.batch_alter_table("extractions", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_extractions_invoice_id"))

    op.drop_table("extractions")
    op.drop_table("vendors")
    op.drop_table("policy_versions")
    with op.batch_alter_table("invoices", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_invoices_file_sha256"))

    op.drop_table("invoices")
    with op.batch_alter_table("audit_events", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_audit_events_invoice_id"))

    op.drop_table("audit_events")
