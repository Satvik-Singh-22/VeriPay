"""M1 pipeline jobs, document pages and ordered audit events

Revision ID: 0002_m1_pipeline
Revises: 5ae1c0fc0bf4
Create Date: 2026-11-29

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0002_m1_pipeline"
down_revision: str | Sequence[str] | None = "5ae1c0fc0bf4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add M1 pipeline tables and audit ordering."""
    with op.batch_alter_table("audit_events", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("sequence", sa.Integer(), nullable=False, server_default="0")
        )

    op.create_table(
        "pipeline_jobs",
        sa.Column("job_id", sa.String(), nullable=False),
        sa.Column("invoice_id", sa.String(), nullable=False),
        sa.Column("stage", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["invoice_id"], ["invoices.invoice_id"]),
        sa.PrimaryKeyConstraint("job_id"),
        sa.UniqueConstraint("invoice_id", "stage", name="uq_pipeline_jobs_invoice_stage"),
    )
    with op.batch_alter_table("pipeline_jobs", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_pipeline_jobs_invoice_id"), ["invoice_id"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_pipeline_jobs_stage"), ["stage"], unique=False)

    op.create_table(
        "document_pages",
        sa.Column("page_id", sa.String(), nullable=False),
        sa.Column("invoice_id", sa.String(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("pdf_type", sa.String(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("words_json", sa.JSON(), nullable=False),
        sa.Column("width", sa.Float(), nullable=False),
        sa.Column("height", sa.Float(), nullable=False),
        sa.Column("method", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(["invoice_id"], ["invoices.invoice_id"]),
        sa.PrimaryKeyConstraint("page_id"),
        sa.UniqueConstraint(
            "invoice_id", "page_number", name="uq_document_pages_invoice_page"
        ),
    )
    with op.batch_alter_table("document_pages", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_document_pages_invoice_id"), ["invoice_id"], unique=False
        )


def downgrade() -> None:
    """Remove M1 pipeline tables and audit ordering."""
    with op.batch_alter_table("document_pages", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_document_pages_invoice_id"))
    op.drop_table("document_pages")

    with op.batch_alter_table("pipeline_jobs", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_pipeline_jobs_stage"))
        batch_op.drop_index(batch_op.f("ix_pipeline_jobs_invoice_id"))
    op.drop_table("pipeline_jobs")

    with op.batch_alter_table("audit_events", schema=None) as batch_op:
        batch_op.drop_column("sequence")
