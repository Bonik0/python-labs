from datetime import datetime

import pytest

from school_lab.db.models import AttemptRow
from school_lab.jobs.models import JobAttempt, JobAttemptRecord


@pytest.mark.parametrize("finished", [False, True])
def test_attempt_record_round_trip(finished):
    started_at = "2026-09-01T10:00:00.123456+00:00"
    finished_at = "2026-09-01T10:00:01+00:00" if finished else None
    attempt = JobAttempt(
        "job",
        1,
        "failed" if finished else "running",
        started_at,
        finished_at,
        "interrupted" if finished else None,
    )
    record = JobAttemptRecord.model_validate(attempt)
    row = AttemptRow(**record.model_dump())
    assert row.started_at == datetime.fromisoformat(started_at)
    assert row.finished_at == (
        datetime.fromisoformat(finished_at) if finished_at else None
    )
    assert JobAttemptRecord.model_validate(row).to_domain() == attempt
