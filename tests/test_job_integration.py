import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from uuid import UUID

import pytest

from school_lab.application import build_application, build_job_service
from school_lab.backend import import_source
from school_lab.errors import AnalysisFailure, ExecutorClosedError, JobNotFoundError
from school_lab.hashing import stable_hash, submission_hash
from school_lab.jobs.retry import RetryPolicy
from school_lab.models import AnalysisContext, Assignment
from school_lab.similarity.analyzer import TokenJaccardAnalyzer
from school_lab.sources import JSONLSource

DATA = Path(__file__).resolve().parents[1] / "data/lab2/submissions.jsonl"
CONTEXT = AnalysisContext(
    Assignment("assignment-01", "from typing import Iterable\n", ())
)
IDS = ("sub-001", "sub-002", "sub-003")


def load_application(search="full"):
    app = build_application(search=search)
    assert not import_source(JSONLSource(DATA), app.submission_service).errors
    return app


async def get_finished(jobs, job):
    async with asyncio.timeout(3):
        while (job := await jobs.get_job(job.job_id)).status in ("queued", "running"):
            await asyncio.sleep(0)
    return job


def test_submit_validates_and_records_job_metadata():
    async def scenario():
        app = load_application()
        submission = app.repository.get(IDS[0])

        def unexpected_factory():
            pytest.fail("Проверка имени создала анализатор")

        app.analysis_service.registry.register("lazy", unexpected_factory)
        jobs = build_job_service(app, retry=RetryPolicy(), queue_limit=1)
        with pytest.raises(ExecutorClosedError):
            await jobs.submit(submission.submission_id, "length", CONTEXT)
        async with jobs:
            with pytest.raises(AnalysisFailure):
                await jobs.submit("missing", "length", CONTEXT)
            with pytest.raises(AnalysisFailure):
                await jobs.submit(
                    submission.submission_id,
                    "length",
                    AnalysisContext(Assignment("other", "", ())),
                )
            for lookup in (jobs.get_job, jobs.get_report, jobs.cancel):
                with pytest.raises(JobNotFoundError):
                    await lookup("unknown")

            job = await jobs.submit(submission.submission_id, "lazy", CONTEXT)
            assert UUID(job.job_id).version == 4
            assert job.attempt_no == 1
            assert job.status == "queued"
            assert job.analyzer_id == "lazy"
            assert job.submission_id == submission.submission_id
            assert job.submission_hash == submission_hash(submission)
            assert job.config_hash == stable_hash(CONTEXT.config_payload())
            assert datetime.fromisoformat(job.created_at).utcoffset() == UTC.utcoffset(
                None
            )
            assert job.started_at is job.finished_at is job.error_code is None
            assert await jobs.get_report(job.job_id) is None
            await jobs.cancel(job.job_id)

    asyncio.run(scenario())


def test_unknown_analyzer_fails_during_execution():
    async def scenario():
        async with build_job_service(
            load_application(), retry=RetryPolicy(), concurrency_limit=1
        ) as jobs:
            unknown = await jobs.submit(IDS[0], "missing", CONTEXT)
            valid = await jobs.submit(IDS[0], "length", CONTEXT)

            assert unknown.status == "queued"
            failed = await get_finished(jobs, unknown)
            assert failed.status == "failed"
            assert failed.error_code == "analysis_failed"
            assert await jobs.get_report(unknown.job_id) is None
            assert (await get_finished(jobs, valid)).status == "succeeded"

    asyncio.run(scenario())


@pytest.mark.parametrize("search", ["full", "index"])
def test_parallel_similarity_matches_sequential(search):
    async def scenario():
        app = load_application(search)
        reference = [
            app.analysis_service.run(submission_id, "token-jaccard", CONTEXT)
            for submission_id in IDS
        ]
        async with build_job_service(app, retry=RetryPolicy()) as jobs:
            queued = [await jobs.submit(sid, "token-jaccard", CONTEXT) for sid in IDS]
            for job, expected in zip(queued, reference, strict=True):
                assert (await get_finished(jobs, job)).status == "succeeded"
                actual = await jobs.get_report(job.job_id)
                assert actual == replace(
                    expected, report_id=actual.report_id, created_at=actual.created_at
                )

    asyncio.run(scenario())


def test_similarity_factories_use_independent_state():
    app = load_application("index")
    registry = app.analysis_service.registry
    first = registry.create("token-jaccard")
    second = registry.create("token-jaccard")
    assert first is not second
    assert (
        len(
            {
                id(service.cache)
                for service in (first.service, second.service, app.similarity_service)
            }
        )
        == 3
    )
    assert (
        len(
            {
                id(service.search)
                for service in (first.service, second.service, app.similarity_service)
            }
        )
        == 3
    )


def test_event_loop_and_submission_acceptance_during_cpu_analysis(monkeypatch):
    async def scenario():
        app = load_application()
        loop = asyncio.get_running_loop()
        entered = asyncio.Event()
        release = Event()
        extract = TokenJaccardAnalyzer.extract_features

        def gated_extract(self, *args):
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(5):
                raise AssertionError("Тест не освободил анализатор")
            return extract(self, *args)

        monkeypatch.setattr(TokenJaccardAnalyzer, "extract_features", gated_extract)
        async with build_job_service(app, retry=RetryPolicy()) as jobs:
            try:
                job = await jobs.submit(IDS[0], "token-jaccard", CONTEXT)
                await asyncio.wait_for(entered.wait(), 3)
                assert (await jobs.get_job(job.job_id)).status == "running"
                source = app.repository.get(IDS[0])
                snapshot = app.repository.iter_by_assignment(source.assignment_id)
                fresh = replace(
                    source,
                    submission_id="synthetic-new",
                    student_id="synthetic-student",
                )
                assert app.submission_service.accept(fresh).status == "accepted"
                assert fresh not in snapshot
            finally:
                release.set()
            assert (await get_finished(jobs, job)).status == "succeeded"
            assert await jobs.get_report(job.job_id) is not None

    asyncio.run(scenario())


def test_processing_error_is_a_successful_report():
    async def scenario():
        app = load_application()
        source = app.repository.get(IDS[0])
        invalid = replace(source, submission_id="synthetic-invalid", code="'''")
        app.submission_service.accept(invalid)
        async with build_job_service(app, retry=RetryPolicy()) as jobs:
            job = await jobs.submit(invalid.submission_id, "token-jaccard", CONTEXT)
            assert (await get_finished(jobs, job)).status == "succeeded"
            report = await jobs.get_report(job.job_id)
            assert [finding.kind for finding in report.findings] == ["processing_error"]

    asyncio.run(scenario())
