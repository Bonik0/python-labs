import asyncio
from dataclasses import replace

import pytest

from school_lab.errors import JobNotFoundError
from school_lab.jobs.models import AnalysisJob
from school_lab.jobs.repository import InMemoryJobRepository
from school_lab.models import AnalysisReport


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "field", [None, "submission_id", "submission_hash", "analyzer_id", "config_hash"]
)
async def test_completion_requires_matching_report(field):
    repository = InMemoryJobRepository()
    now = "2026-09-01T10:00:00+00:00"
    job = AnalysisJob("job", "s", "digest", "length", "config", "queued", 1, now, "key")
    await repository.add(job)
    running = replace(job, status="running", started_at=now)
    await repository.update(running)
    succeeded = replace(running, status="succeeded", finished_at=now)
    report = AnalysisReport(
        "report", "s", "digest", "length", "1", "config", (), now, False
    )
    invalid = replace(report, **{field: "other"}) if field else None
    with pytest.raises(ValueError if field else TypeError):
        await repository.complete(succeeded, invalid)
    assert await repository.get(job.job_id) == running
    assert await repository.get_report(job.job_id) is None


def test_success_and_report_are_saved_together():
    async def scenario():
        repository = InMemoryJobRepository()
        created_at = "2026-09-01T10:00:00+00:00"
        job = AnalysisJob(
            "job", "s", "digest", "length", "config", "queued", 1, created_at, "key"
        )
        assert await repository.get(job.job_id) is None
        await repository.add(job)
        assert await repository.get(job.job_id) == job
        running = replace(job, status="running", started_at=created_at)
        await repository.update(running)
        succeeded = replace(running, status="succeeded", finished_at=created_at)
        report = AnalysisReport(
            "report", "s", "digest", "length", "1", "config", (), created_at, False
        )

        with pytest.raises(ValueError):
            await repository.update(succeeded)
        assert await repository.get(job.job_id) == running
        assert await repository.get_report(job.job_id) is None

        await repository.complete(succeeded, report)
        assert await repository.get(job.job_id) == succeeded
        assert await repository.get_report(job.job_id) == report
        with pytest.raises(ValueError):
            await repository.update(replace(succeeded, status="cancelled"))
        assert await repository.get(job.job_id) == succeeded

        with pytest.raises(JobNotFoundError, match="missing"):
            await repository.update(replace(running, job_id="missing"))
        with pytest.raises(JobNotFoundError, match="missing"):
            await repository.complete(replace(succeeded, job_id="missing"), report)
        assert await repository.get("missing") is None
        assert await repository.get_report("missing") is None

    asyncio.run(scenario())
