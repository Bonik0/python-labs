import asyncio
import os
from dataclasses import replace
from uuid import uuid4

import pytest
import pytest_asyncio
from dotenv import dotenv_values
from sqlalchemy import delete

from school_lab.db.models import JobRow, ReportRow, SubmissionRow
from school_lab.db.session import connect
from school_lab.dto import SubmissionInput
from school_lab.errors import InvalidJobTransition, JobNotFoundError
from school_lab.jobs.models import AnalysisJob, utc_timestamp
from school_lab.jobs.repository import InMemoryJobRepository, PostgresJobRepository
from school_lab.models import AnalysisReport
from school_lab.repositories import PostgresSubmissionRepository

pytestmark = pytest.mark.asyncio


@pytest.fixture
def job():
    sid = str(uuid4())
    return AnalysisJob(
        sid, sid, "digest", "length", "config", "queued", 1, utc_timestamp(), sid
    )


@pytest.fixture
def report(job):
    return AnalysisReport(
        job.job_id,
        job.submission_id,
        "digest",
        "length",
        "1",
        "config",
        (),
        job.created_at,
        False,
    )


@pytest_asyncio.fixture(params=["memory", "postgres"])
async def repository(request, job, payload):
    if request.param == "memory":
        yield InMemoryJobRepository()
        return
    url = os.getenv("TEST_DATABASE_URL") or dotenv_values(".env").get(
        "TEST_DATABASE_URL"
    )
    if not url:
        pytest.skip("Требуется TEST_DATABASE_URL")
    engine, sessions = connect(url)
    try:
        payload["submission_id"] = job.submission_id
        submission = SubmissionInput.model_validate(payload).to_domain()
        await PostgresSubmissionRepository(sessions).add_if_absent(submission)
        yield PostgresJobRepository(sessions)
    finally:
        async with sessions.begin() as session:
            await session.execute(
                delete(ReportRow).where(ReportRow.job_id == job.job_id)
            )
            await session.execute(delete(JobRow).where(JobRow.job_id == job.job_id))
            await session.execute(
                delete(SubmissionRow).where(
                    SubmissionRow.submission_id == job.submission_id
                )
            )
        await engine.dispose()


@pytest.mark.parametrize(
    "field", [None, "submission_id", "submission_hash", "analyzer_id", "config_hash"]
)
async def test_completion_requires_matching_report(repository, job, report, field):
    await repository.add(job)
    _, attempt = await repository.start_attempt(job.job_id)
    invalid = replace(report, **{field: "other"}) if field else None
    with pytest.raises(ValueError if field else TypeError):
        await repository.complete(job.job_id, 1, invalid)
    assert (await repository.get(job.job_id)).status == "running"
    assert await repository.attempts(job.job_id) == [attempt]
    assert await repository.get_report(job.job_id) is None


async def test_success_and_report_are_saved_together(repository, job, report):
    jid = job.job_id
    assert await repository.get(jid) is None
    with pytest.raises(JobNotFoundError):
        await repository.start_attempt(jid)
    with pytest.raises(JobNotFoundError):
        await repository.complete(jid, 1, report)
    await repository.add(job)
    assert await repository.get(jid) == job
    running, attempt = await repository.start_attempt(jid)
    assert running == await repository.get(jid)
    assert running.started_at == attempt.started_at
    snapshot = await repository.attempts(jid)
    with pytest.raises(InvalidJobTransition):
        await repository.start_attempt(jid)
    done, saved = await repository.complete(jid, 1, report)
    assert saved == report
    assert done == await repository.get(jid)
    assert done.status == "succeeded" and done.finished_at
    assert snapshot == [attempt]
    assert await repository.complete(jid, 1, replace(report, report_id="another")) == (
        done,
        report,
    )
    with pytest.raises(InvalidJobTransition):
        await repository.cancel(jid)
    assert await repository.get(jid) == done
    assert await repository.get_report(jid) == report
    assert await repository.attempts(jid) == [
        replace(attempt, status="succeeded", finished_at=done.finished_at)
    ]


async def test_stale_attempt_cannot_finish_next_attempt(repository, job, report):
    jid = job.job_id
    await repository.add(job)
    _, first = await repository.start_attempt(jid)
    await repository.requeue(jid, first.attempt_no, "interrupted")
    _, second = await repository.start_attempt(jid)
    assert second.attempt_no == 2
    before = await repository.attempts(jid)
    assert before[0].status == "failed" and before[0].error_code == "interrupted"
    with pytest.raises(InvalidJobTransition):
        await repository.complete(jid, 1, report)
    with pytest.raises(InvalidJobTransition):
        await repository.requeue(jid, 1, "interrupted")
    with pytest.raises(InvalidJobTransition):
        await repository.fail(jid, "timeout", attempt_no=1, timed_out=True)
    assert await repository.attempts(jid) == before
    assert await repository.get_report(jid) is None
    assert (await repository.get(jid)).started_at == second.started_at
    await repository.complete(jid, 2, report)
    assert (await repository.attempts(jid))[0] == before[0]


async def test_cancel_before_start(repository, job):
    await repository.add(job)
    cancelled = await repository.cancel(job.job_id)
    assert cancelled.status == "cancelled"
    assert await repository.attempts(job.job_id) == []


async def test_concurrent_completion_returns_one_report(repository, job, report):
    await repository.add(job)
    await repository.start_attempt(job.job_id)
    other = replace(report, report_id=str(uuid4()))
    first, second = await asyncio.gather(
        repository.complete(job.job_id, 1, report),
        repository.complete(job.job_id, 1, other),
    )
    assert first == second
    done, saved = first
    assert done == await repository.get(job.job_id)
    assert saved in (report, other)
    assert await repository.list_reports(job.submission_id) == [saved]
    assert len(await repository.attempts(job.job_id)) == 1
