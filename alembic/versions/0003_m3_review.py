"""Store the evidence snapshot on decision runs (M3).

Revision ID: 0003_m3_review
Revises: 0002_m1_pipeline
Create Date: 2026-12-01

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003_m3_review"
down_revision: str | Sequence[str] | None = "0002_m1_pipeline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the evidence snapshot used by the review screen."""
    with op.batch_alter_table("decision_runs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("evidence_json", sa.JSON(), nullable=True))


def downgrade() -> None:
    """Drop the evidence snapshot."""
    with op.batch_alter_table("decision_runs", schema=None) as batch_op:
        batch_op.drop_column("evidence_json")
