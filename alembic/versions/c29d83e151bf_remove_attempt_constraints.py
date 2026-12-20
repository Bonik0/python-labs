"""Убрать проверки состояния попыток и частичный индекс."""

import sqlalchemy as sa

from alembic import op

revision = "c29d83e151bf"
down_revision = "f4a361d79bc2"


def upgrade() -> None:
    op.drop_index("uq_job_attempts_running", table_name="job_attempts")
    for name in ("ck_attempt_finished", "ck_attempt_status", "ck_attempt_positive"):
        op.drop_constraint(name, "job_attempts", type_="check")


def downgrade() -> None:
    op.create_check_constraint("ck_attempt_positive", "job_attempts", "attempt_no > 0")
    op.create_check_constraint(
        "ck_attempt_status",
        "job_attempts",
        "status IN ('running', 'succeeded', 'failed', 'timed_out', 'cancelled')",
    )
    op.create_check_constraint(
        "ck_attempt_finished",
        "job_attempts",
        "(status = 'running') = (finished_at IS NULL)",
    )
    op.create_index(
        "uq_job_attempts_running",
        "job_attempts",
        ["job_id"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )
