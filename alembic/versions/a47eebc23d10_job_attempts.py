"""История автоматических попыток ЛР4."""

import sqlalchemy as sa
from alembic import op

revision = "a47eebc23d10"
down_revision = "3975625874fd"


def upgrade() -> None:
    op.create_table(
        "job_attempts",
        sa.Column(
            "job_id",
            sa.Text(),
            sa.ForeignKey("analysis_jobs.job_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("attempt_no", sa.Integer(), primary_key=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("error_code", sa.Text()),
    )
    op.execute("""INSERT INTO job_attempts (job_id, attempt_no, status, started_at)
        SELECT job_id, 1, status, COALESCE(started_at, created_at)
        FROM analysis_jobs WHERE status = 'running'""")


def downgrade() -> None:
    op.drop_table("job_attempts")
