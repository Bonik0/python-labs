import asyncio
from dataclasses import replace
from threading import Event, Lock

import pytest

from school_lab.analyzers import make_report
from school_lab.application import build_application, build_job_service
from school_lab.errors import ExecutorClosedError, QueueFullError
from school_lab.jobs.repository import InMemoryJobRepository
from school_lab.models import AIDeclaration, AnalysisContext, Assignment, Submission

CONTEXT = AnalysisContext(Assignment("synthetic", "", ()))
SUBMISSION = Submission(
    1,
    "s0",
    "u0",
    "synthetic",
    "2026-09-01T10:00:00+00:00",
    "",
    "x = 1\n",
    None,
    AIDeclaration(False, None, None, False),
)


class SlowAnalyzer:
    analyzer_id = "slow"
    analyzer_version = "1"

    def __init__(self):
        self.release = Event()
        self.blocked = set()
        self.failed = set()
        self.started = asyncio.Queue()
        self.loop = asyncio.get_running_loop()
        self.lock = Lock()
        self.calls = []
        self.active = self.peak = 0

    def analyze(self, submission, context):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
            self.calls.append(submission.submission_id)
        self.loop.call_soon_threadsafe(
            self.started.put_nowait, submission.submission_id
        )
        try:
            if submission.submission_id in self.blocked and not self.release.wait(5):
                raise AssertionError("Тест не освободил анализатор")
            if submission.submission_id in self.failed:
                raise TimeoutError("Исключение анализатора")
            return make_report(
                submission, context, self.analyzer_id, self.analyzer_version, ()
            )
        finally:
            with self.lock:
                self.active -= 1


def setup_jobs(count, **limits):
    app = build_application()
    for i in range(count):
        app.submission_service.accept(replace(SUBMISSION, submission_id=f"s{i}"))
    analyzer = SlowAnalyzer()
    app.analysis_service.registry.register("slow", lambda: analyzer)
    return app, build_job_service(app, **limits), analyzer


async def wait_for_status(jobs, job, status):
    async with asyncio.timeout(3):
        while (current := await jobs.get_job(job.job_id)).status != status:
            await asyncio.sleep(0)
    return current


def test_twenty_jobs_respect_concurrency_and_collect_errors():
    async def scenario():
        _, jobs, analyzer = setup_jobs(20)
        analyzer.blocked.update(("s0", "s1", "s2"))
        analyzer.failed.add("s3")
        async with jobs:
            # Даём всем воркерам перейти к ожиданию до поступления пакета.
            await asyncio.sleep(0)
            try:
                submitted = [
                    await jobs.submit(f"s{i}", "slow", CONTEXT) for i in range(20)
                ]
                started = {
                    await asyncio.wait_for(analyzer.started.get(), 3) for _ in range(3)
                }
                assert started == analyzer.blocked
                assert analyzer.active == 3
                assert (await jobs.get_job(submitted[3].job_id)).status == "queued"
            finally:
                analyzer.release.set()

            for i, job in enumerate(submitted):
                status = "failed" if i == 3 else "succeeded"
                result = await wait_for_status(jobs, job, status)
                report = await jobs.get_report(job.job_id)
                assert (report is None) == (i == 3)
                assert result.error_code == ("analysis_failed" if i == 3 else None)
                assert result.created_at <= result.started_at <= result.finished_at
                assert await jobs.cancel(job.job_id) == result
        assert analyzer.peak == 3
        assert len(analyzer.calls) == 20
        assert analyzer.active == 0

    asyncio.run(scenario())


def test_executor_accepts_jobs_after_queue_empties():
    async def scenario():
        _, jobs, analyzer = setup_jobs(3, concurrency_limit=1, queue_limit=1)
        async with jobs:
            await asyncio.sleep(0)
            cancelled = await jobs.submit("s0", "slow", CONTEXT)
            await jobs.cancel(cancelled.job_id)
            # Воркер просыпается по сигналу, но очередь уже пуста.
            await asyncio.sleep(0)
            for submission_id in ("s1", "s2"):
                job = await jobs.submit(submission_id, "slow", CONTEXT)
                await wait_for_status(jobs, job, "succeeded")
        assert analyzer.calls == ["s1", "s2"]

    asyncio.run(scenario())


def test_overflow_is_immediate_and_cancelling_queued_job_frees_space():
    async def scenario():
        app, jobs, analyzer = setup_jobs(3, concurrency_limit=1, queue_limit=1)
        analyzer.blocked.add("s0")
        async with jobs:
            try:
                running = await jobs.submit("s0", "slow", CONTEXT)
                assert await asyncio.wait_for(analyzer.started.get(), 3) == "s0"
                proposed = await asyncio.gather(
                    *(jobs.submit(sid, "slow", CONTEXT) for sid in ("s1", "s2")),
                    return_exceptions=True,
                )
                queued, rejected = proposed
                assert isinstance(rejected, QueueFullError)
                assert app.repository.get("s2") is not None
                assert len(jobs._repository._jobs) == 2

                cancelled = await jobs.cancel(queued.job_id)
                assert cancelled.status == "cancelled"
                assert cancelled.started_at is None
                assert await jobs.cancel(queued.job_id) == cancelled
                replacement = await jobs.submit("s2", "slow", CONTEXT)
            finally:
                analyzer.release.set()
            await wait_for_status(jobs, running, "succeeded")
            await wait_for_status(jobs, replacement, "succeeded")
        assert analyzer.calls == ["s0", "s2"]

    asyncio.run(scenario())


@pytest.mark.parametrize("terminal", ["cancelled", "timed_out"])
def test_worker_holds_slot_until_sync_call_finishes(terminal):
    async def scenario():
        _, jobs, analyzer = setup_jobs(2, concurrency_limit=1, timeout_seconds=0.1)
        analyzer.blocked.add("s0")
        async with jobs:
            try:
                original = await jobs.submit("s0", "slow", CONTEXT)
                assert await asyncio.wait_for(analyzer.started.get(), 3) == "s0"
                queued = await jobs.submit("s1", "slow", CONTEXT)
                if terminal == "cancelled":
                    await jobs.cancel(original.job_id)
                finished = await wait_for_status(jobs, original, terminal)
                assert finished.error_code == (
                    "timeout" if terminal == "timed_out" else terminal
                )
                assert analyzer.active == 1
                assert (await jobs.get_job(queued.job_id)).status == "queued"
                assert await jobs.cancel(original.job_id) == finished
            finally:
                analyzer.release.set()
            await wait_for_status(jobs, queued, "succeeded")
            assert await jobs.get_job(original.job_id) == finished
            assert await jobs.get_report(original.job_id) is None
        assert analyzer.peak == 1

    asyncio.run(scenario())


def test_shutdown_cancels_jobs_and_waits_for_sync_call():
    async def scenario():
        _, jobs, analyzer = setup_jobs(2, concurrency_limit=1)
        analyzer.blocked.add("s0")
        await jobs.__aenter__()
        running = await jobs.submit("s0", "slow", CONTEXT)
        queued = await jobs.submit("s1", "slow", CONTEXT)
        assert await asyncio.wait_for(analyzer.started.get(), 3) == "s0"
        closing = asyncio.create_task(jobs.__aexit__(None, None, None))
        try:
            await wait_for_status(jobs, queued, "cancelled")
            await wait_for_status(jobs, running, "cancelled")
            with pytest.raises(ExecutorClosedError):
                await jobs.submit("s1", "slow", CONTEXT)
            for _ in range(2):
                closing.cancel()
                await asyncio.sleep(0)
                assert not closing.done()
        finally:
            analyzer.release.set()
            with pytest.raises(asyncio.CancelledError):
                await closing
        assert analyzer.active == 0
        assert analyzer.calls == ["s0"]
        assert await jobs.get_report(running.job_id) is None

    asyncio.run(scenario())


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_submission", ["s0", "s1"])
async def test_shutdown_waits_even_if_cancellation_write_fails(
    monkeypatch, failed_submission
):
    attempted = asyncio.Event()
    update = InMemoryJobRepository.update

    async def fail_cancellation(self, job):
        if job.status == "cancelled" and job.submission_id == failed_submission:
            attempted.set()
            raise OSError("Не удалось сохранить отмену")
        await update(self, job)

    monkeypatch.setattr(InMemoryJobRepository, "update", fail_cancellation)
    _, jobs, analyzer = setup_jobs(2, concurrency_limit=1)
    analyzer.blocked.add("s0")
    await jobs.__aenter__()
    running = await jobs.submit("s0", "slow", CONTEXT)
    queued = await jobs.submit("s1", "slow", CONTEXT)
    await asyncio.wait_for(analyzer.started.get(), 3)
    closing = asyncio.create_task(jobs.__aexit__(None, None, None))
    try:
        await asyncio.wait_for(attempted.wait(), 3)
        assert not closing.done()
        assert analyzer.active == 1
    finally:
        analyzer.release.set()
    with pytest.raises(OSError, match="Не удалось сохранить отмену"):
        await closing
    assert analyzer.active == 0
    assert await jobs.get_report(running.job_id) is None

    async with jobs:
        assert (await jobs.get_job(running.job_id)).error_code == "interrupted"
        expected = "interrupted" if failed_submission == "s1" else "cancelled"
        assert (await jobs.get_job(queued.job_id)).error_code == expected
        fresh = await jobs.submit("s1", "slow", CONTEXT)
        await wait_for_status(jobs, fresh, "succeeded")
    assert analyzer.calls == ["s0", "s1"]


@pytest.mark.parametrize(
    "parameter", ["concurrency_limit", "queue_limit", "timeout_seconds"]
)
@pytest.mark.parametrize("value", [0, -1])
def test_nonpositive_limits(parameter, value):
    with pytest.raises(ValueError):
        build_job_service(build_application(), **{parameter: value})


@pytest.mark.asyncio
async def test_key_retry_and_full_queue():
    from school_lab.errors import IdempotencyConflict

    _, jobs, analyzer = setup_jobs(2, concurrency_limit=1, queue_limit=1)
    analyzer.blocked.add("s0")
    analyzer.failed.add("s0")
    async with jobs:
        try:
            job = await jobs.submit("s0", "slow", CONTEXT, "first")
            await asyncio.wait_for(analyzer.started.get(), 3)
            await jobs.submit("s1", "slow", CONTEXT, "other")
            assert (
                await jobs.submit("s0", "slow", CONTEXT, "first")
            ).job_id == job.job_id
            for sid, name, ctx in [
                ("s1", "slow", CONTEXT),
                ("s0", "length", CONTEXT),
                ("s0", "slow", replace(CONTEXT, config_version="2")),
            ]:
                with pytest.raises(IdempotencyConflict):
                    await jobs.submit(sid, name, ctx, "first")
            with pytest.raises(QueueFullError):
                await jobs.submit("s0", "slow", CONTEXT, "retry")
        finally:
            analyzer.release.set()
        failed = await wait_for_status(jobs, job, "failed")
        assert await jobs.submit("s0", "slow", CONTEXT, "first") == failed
        analyzer.failed.clear()
        retry = await jobs.submit("s0", "slow", CONTEXT, "retry")
        assert retry.attempt_no == 2
        await wait_for_status(jobs, retry, "succeeded")
        assert await jobs.get_job(job.job_id) == failed
        assert analyzer.calls.count("s0") == 2


@pytest.mark.asyncio
async def test_worker_logs_failed_commit_before_shutdown(monkeypatch, caplog):
    commit_attempted = asyncio.Event()

    async def complete(self, job, report):
        commit_attempted.set()
        raise RuntimeError("Не удалось сохранить отчёт")

    monkeypatch.setattr(InMemoryJobRepository, "complete", complete)
    _, jobs, analyzer = setup_jobs(1, concurrency_limit=1)
    async with jobs:
        job = await jobs.submit("s0", "slow", CONTEXT, "first")
        await asyncio.wait_for(commit_attempted.wait(), 3)
        assert job.job_id in caplog.text
        assert "RuntimeError" in caplog.text
        assert (await jobs.get_job(job.job_id)).status == "running"
        assert await jobs.get_report(job.job_id) is None
    assert caplog.text.count(job.job_id) == 1
    assert analyzer.active == 0
