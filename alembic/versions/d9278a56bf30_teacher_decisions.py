"""Keep teacher decisions separately from analysis results."""

import sqlalchemy as sa
from alembic import op

revision = "d9278a56bf30"
down_revision = "c29d83e151bf"


def upgrade():
    op.create_table(
        "teacher_decisions",
        sa.Column("decision_id", sa.Text(), primary_key=True),
        sa.Column(
            "report_id",
            sa.Text(),
            sa.ForeignKey("analysis_reports.report_id"),
            nullable=False,
            index=True,
        ),
        sa.Column("teacher_id", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("rationale", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("teacher_decisions")
