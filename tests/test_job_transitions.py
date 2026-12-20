from dataclasses import replace

import pytest

from school_lab.errors import InvalidJobTransition
from school_lab.jobs import transitions
from school_lab.jobs.models import AnalysisJob, JobAttempt

START = "2026-09-01T10:00:00+00:00"
END = "2026-09-01T10:01:00+00:00"
QUEUED = AnalysisJob(
    "job", "s", "digest", "length", "config", "queued", 1, START, "key"
)
RUNNING = replace(QUEUED, status="running", started_at=START)
ACTIVE = JobAttempt("job", 1, "running", START)


@pytest.mark.parametrize(
    ("operation", "kwargs"),
    [
        (transitions.requeue, {"attempt_no": 1, "error_code": "interrupted"}),
        (transitions.cancel, {}),
        (transitions.fail, {"attempt_no": 1, "error_code": "analysis_failed"}),
        (
            transitions.fail,
            {"attempt_no": 1, "error_code": "timeout", "timed_out": True},
        ),
        (transitions.complete, {"attempt_no": 1}),
    ],
)
def test_running_requires_active_attempt(operation, kwargs):
    closed = replace(ACTIVE, status="failed", finished_at=END, error_code="interrupted")
    for last in (None, closed, replace(ACTIVE, job_id="other")):
        with pytest.raises(InvalidJobTransition):
            operation(RUNNING, last, END, **kwargs)


def test_queued_cannot_have_active_attempt():
    with pytest.raises(InvalidJobTransition):
        transitions.start_attempt(QUEUED, ACTIVE, START)


def test_requeue_closes_only_the_attempt():
    queued, failed = transitions.requeue(
        RUNNING, ACTIVE, END, attempt_no=1, error_code="interrupted"
    )
    assert queued.status == "queued" and queued.finished_at is None
    assert failed == replace(
        ACTIVE, status="failed", finished_at=END, error_code="interrupted"
    )
    running, second = transitions.start_attempt(queued, failed, END)
    assert running.error_code is None
    assert second == JobAttempt("job", 2, "running", END)


def test_queued_failure_keeps_previous_attempt_closed():
    closed = replace(ACTIVE, status="failed", finished_at=END, error_code="interrupted")
    failed, change = transitions.fail(
        QUEUED, closed, END, error_code="context_mismatch"
    )
    assert failed.status == "failed" and failed.finished_at == END
    assert change is None
    with pytest.raises(InvalidJobTransition):
        transitions.fail(QUEUED, closed, END, error_code="timeout", timed_out=True)
