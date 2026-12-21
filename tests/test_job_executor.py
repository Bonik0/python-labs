import asyncio
import json
from dataclasses import replace
from threading import Event, Lock

import pytest

from school_lab.analyzers import make_report
from school_lab.application import build_application, build_job_service
from school_lab.errors import ExecutorClosedError, QueueFullError
from school_lab.jobs.repository import InMemoryJobRepository
from school_lab.jobs.retry import RetryPolicy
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
                raise ValueError("Исключение анализатора")
            return make_report(
                submission, context, self.analyzer_id, self.analyzer_version, ()
            )
        finally:
            with self.lock:
                self.active -= 1


def setup_jobs(count, *, retry=None, **limits):
    app = build_application()
    for i in range(count):
        app.submission_service.accept(replace(SUBMISSION, submission_id=f"s{i}"))
    analyzer = SlowAnalyzer()
    app.analysis_service.registry.register(
        "slow", lambda: analyzer, version=analyzer.analyzer_version
    )
    jobs = build_job_service(app, retry=retry or RetryPolicy(), **limits)
    return app, jobs, analyzer


@pytest.mark.asyncio
async def test_job_service_ready_only_inside_context():
    _, jobs, _ = setup_jobs(1)
    assert not jobs.ready
    async with jobs as service:
        assert service is jobs
        assert service.ready
    assert not jobs.ready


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
                assert await jobs._repository.attempts(queued.job_id) == []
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
            (attempt,) = await jobs._repository.attempts(original.job_id)
            assert attempt.status == terminal
            assert attempt.error_code == finished.error_code
            assert attempt.finished_at == finished.finished_at
        assert analyzer.peak == 1

    asyncio.run(scenario())


def test_shutdown_preserves_jobs_and_waits_for_sync_call():
    async def scenario():
        _, jobs, analyzer = setup_jobs(2, concurrency_limit=1)
        analyzer.blocked.add("s0")
        await jobs.__aenter__()
        running = await jobs.submit("s0", "slow", CONTEXT)
        queued = await jobs.submit("s1", "slow", CONTEXT)
        assert await asyncio.wait_for(analyzer.started.get(), 3) == "s0"
        closing = asyncio.create_task(jobs.__aexit__(None, None, None))
        try:
            await asyncio.sleep(0)
            assert (await jobs.get_job(queued.job_id)).status == "queued"
            assert (await jobs.get_job(running.job_id)).status == "running"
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


@pytest.mark.parametrize(
    "parameter", ["concurrency_limit", "queue_limit", "timeout_seconds"]
)
@pytest.mark.parametrize("value", [0, -1])
def test_nonpositive_limits(parameter, value):
    with pytest.raises(ValueError):
        build_job_service(
            build_application(), retry=RetryPolicy(), **{parameter: value}
        )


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

    async def complete(self, job_id, attempt_no, report):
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
    errors = [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == "uvicorn.error.jobs" and "worker_error" in record.getMessage()
    ]
    assert len(errors) == 1
    assert errors[0]["status"] == "running"
    assert errors[0]["analyzer_version"] == analyzer.analyzer_version
    assert errors[0]["attempt_no"] == 1
    assert analyzer.active == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("failures", [2, 3])
async def test_transient_history_and_logs(failures, caplog, monkeypatch):
    delays = []

    async def pause(delay):
        delays.append(delay)

    monkeypatch.setattr("school_lab.jobs.retry.sleep", pause)
    retry = RetryPolicy(jitter=lambda: 0.1)
    _, jobs, analyzer = setup_jobs(1, retry=retry)
    calls = 0
    original = analyzer.analyze

    def analyze(submission, context):
        nonlocal calls
        calls += 1
        if calls <= failures:
            raise ConnectionError("token-secret " + submission.code)
        return original(submission, context)

    analyzer.analyze = analyze
    caplog.set_level("INFO", logger="uvicorn.error.jobs")
    status = "succeeded" if failures == 2 else "failed"
    async with jobs:
        job = await jobs.submit("s0", "slow", CONTEXT, "private-key")
        result = await wait_for_status(jobs, job, status)
        assert result.error_code == (None if failures == 2 else "retry_exhausted")
        assert calls == 3 and delays == [0.6, 1.1]
        history = await jobs._repository.attempts(job.job_id)
        assert [a.status for a in history] == ["failed", "failed", status]
        summary = await jobs.summary()
        assert summary["statuses"] == {status: 1} and summary["retries"] == 2
        assert summary["total_ms"] >= summary["average_ms"] >= 0
        assert len(await jobs.list_reports("s0")) == int(failures == 2)
    assert all(
        value not in caplog.text for value in ("private-key", "token-secret", "x = 1")
    )
    events = [
        json.loads(r.message) for r in caplog.records if r.name == "uvicorn.error.jobs"
    ]
    assert [(e["event"], e["status"], e["attempt_no"]) for e in events] == [
        ("queued", "queued", 0),
        ("started", "running", 1),
        ("retry", "queued", 1),
        ("started", "running", 2),
        ("retry", "queued", 2),
        ("started", "running", 3),
        ("completed" if status == "succeeded" else "finished", status, 3),
    ]
    for event in events:
        assert event["analyzer_version"] == analyzer.analyzer_version
        assert event["correlation_id"] == event["job_id"] == job.job_id
        assert {
            "status",
            "duration_ms",
            "error_code",
            "analyzer_version",
        } <= event.keys()


@pytest.mark.asyncio
async def test_cancel_during_backoff(monkeypatch):
    waiting = asyncio.Event()
    release = asyncio.Event()

    async def pause(delay):
        waiting.set()
        await release.wait()

    monkeypatch.setattr("school_lab.jobs.retry.sleep", pause)
    _, jobs, analyzer = setup_jobs(1)

    def fail(*args):
        raise TimeoutError

    analyzer.analyze = fail
    async with jobs:
        job = await jobs.submit("s0", "slow", CONTEXT)
        try:
            await asyncio.wait_for(waiting.wait(), 2)
            await jobs.cancel(job.job_id)
        finally:
            release.set()
    async with jobs:
        await jobs.recover_jobs((CONTEXT,))
        assert (await jobs.get_job(job.job_id)).status == "cancelled"
        assert len(await jobs._repository.attempts(job.job_id)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("committed", [False, True])
async def test_uncertain_commit_reuses_calculation(committed, monkeypatch):
    monkeypatch.setattr("school_lab.jobs.retry.sleep", lambda _: asyncio.sleep(0))
    _, jobs, analyzer = setup_jobs(1)
    repo = jobs._repository
    save = repo.complete
    calls = []

    async def complete(job_id, attempt_no, report):
        calls.append(report.report_id)
        if len(calls) == 1:
            if committed:
                await save(job_id, attempt_no, report)
            raise ConnectionError
        return await save(job_id, attempt_no, report)

    repo.complete = complete
    async with jobs:
        job = await jobs.submit("s0", "slow", CONTEXT)
        await wait_for_status(jobs, job, "succeeded")
        async with asyncio.timeout(2):
            while len(calls) < 2:
                await asyncio.sleep(0)
    assert analyzer.calls == ["s0"]
    assert calls == [(await jobs.get_report(job.job_id)).report_id] * 2
    assert len(await repo.attempts(job.job_id)) == 1


@pytest.mark.asyncio
async def test_restoring_backlog_and_exhausted_job():
    _, jobs, analyzer = setup_jobs(4, concurrency_limit=1, queue_limit=1)
    repo = jobs._repository
    async with jobs:
        first = await jobs.submit("s0", "slow", CONTEXT)
        await wait_for_status(jobs, first, "succeeded")
    from school_lab.hashing import submission_hash

    for i in range(1, 4):
        sid = f"s{i}"
        queued = replace(
            first,
            job_id=sid,
            idempotency_key=sid,
            submission_id=sid,
            submission_hash=submission_hash(replace(SUBMISSION, submission_id=sid)),
        )
        await repo.add(queued)
    for i in range(3):
        _, attempt = await repo.start_attempt(queued.job_id)
        if i < 2:
            await repo.requeue(
                queued.job_id, attempt.attempt_no, "dependency_unavailable"
            )
    async with jobs:
        await jobs.recover_jobs((CONTEXT,))
        for sid in ("s1", "s2"):
            await wait_for_status(jobs, await jobs.get_job(sid), "succeeded")
        assert (await jobs.get_job("s3")).error_code == "retry_exhausted"
        assert len(await repo.attempts("s3")) == 3
    assert analyzer.calls == ["s0", "s1", "s2"]


@pytest.mark.asyncio
async def test_recovery_uses_only_contexts_supplied_at_startup():
    _, jobs, analyzer = setup_jobs(1)
    async with jobs:
        first = await jobs.submit("s0", "slow", CONTEXT)
        await wait_for_status(jobs, first, "succeeded")

    queued = replace(first, job_id="pending", idempotency_key="pending")
    await jobs._repository.add(queued)
    with pytest.raises(ExecutorClosedError):
        await jobs.recover_jobs((CONTEXT,))

    async with jobs:
        assert (await jobs.get_job(queued.job_id)).status == "queued"
        await jobs.recover_jobs(())
        failed = await jobs.get_job(queued.job_id)
        assert failed.status == "failed"
        assert failed.error_code == "context_mismatch"
        assert await jobs._repository.attempts(queued.job_id) == []
    assert analyzer.calls == ["s0"]


@pytest.mark.asyncio
async def test_recovery_skips_changed_submission_and_runs_valid_job():
    _, jobs, analyzer = setup_jobs(1, retry=RetryPolicy(max_attempts=1))
    async with jobs:
        original = await jobs.submit("s0", "slow", CONTEXT)
        await wait_for_status(jobs, original, "succeeded")

    repo = jobs._repository
    changed = replace(
        original, job_id="changed", idempotency_key="changed", submission_hash="old"
    )
    valid = replace(original, job_id="valid", idempotency_key="valid")
    await repo.add(changed)
    await repo.start_attempt(changed.job_id)
    await repo.add(valid)

    async with jobs:
        await jobs.recover_jobs((CONTEXT,))
        await wait_for_status(jobs, valid, "succeeded")
        failed = await jobs.get_job(changed.job_id)
        assert failed.status == "failed"
        assert failed.error_code == "context_mismatch"
        (attempt,) = await repo.attempts(changed.job_id)
        assert attempt.status == "failed"
        assert attempt.error_code == "context_mismatch"
        assert await jobs.get_report(changed.job_id) is None
    assert analyzer.calls == ["s0", "s0"]


@pytest.mark.asyncio
async def test_recovery_retries_without_starting_partial_backlog(monkeypatch, caplog):
    _, jobs, analyzer = setup_jobs(1, concurrency_limit=1, queue_limit=1)
    repo = jobs._repository
    async with jobs:
        original = await jobs.submit("s0", "slow", CONTEXT)
        await wait_for_status(jobs, original, "succeeded")

    for jid in ("first", "second"):
        await repo.add(replace(original, job_id=jid, idempotency_key=jid))
    await repo.start_attempt("first")
    attempts = repo.attempts

    async def unavailable_on_second(job_id):
        if job_id == "second":
            raise ConnectionError
        return await attempts(job_id)

    caplog.set_level("INFO", logger="uvicorn.error.jobs")
    async with jobs:
        with monkeypatch.context() as patch:
            patch.setattr(repo, "attempts", unavailable_on_second)
            with pytest.raises(ConnectionError):
                await jobs.recover_jobs((CONTEXT,))
        assert (await attempts("first"))[0].error_code == "interrupted"
        assert not await attempts("second")
        await jobs.recover_jobs((CONTEXT,))
        for jid in ("first", "second"):
            await wait_for_status(jobs, await jobs.get_job(jid), "succeeded")

    events = [
        json.loads(r.message) for r in caplog.records if r.name == "uvicorn.error.jobs"
    ]
    assert all(e["analyzer_version"] == analyzer.analyzer_version for e in events)
    assert [e["job_id"] for e in events if e["event"] == "recovered"] == [
        "first",
        "second",
    ]
    assert [a.status for a in await attempts("first")] == ["failed", "succeeded"]
    assert [a.status for a in await attempts("second")] == ["succeeded"]
    assert analyzer.calls == ["s0", "s0", "s0"]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["failed", "timed_out"])
async def test_analyzer_metadata_on_unsuccessful_attempt(status, caplog):
    _, jobs, analyzer = setup_jobs(
        1, timeout_seconds=0.05 if status == "timed_out" else 3
    )
    caplog.set_level("INFO", logger="uvicorn.error.jobs")
    if status == "failed":
        analyzer.failed.add("s0")
    else:
        analyzer.blocked.add("s0")
    async with jobs:
        try:
            job = await jobs.submit("s0", "slow", CONTEXT)
            await wait_for_status(jobs, job, status)
        finally:
            analyzer.release.set()
    events = [
        json.loads(r.message) for r in caplog.records if r.name == "uvicorn.error.jobs"
    ]
    assert [e["event"] for e in events] == ["queued", "started", "finished"]
    assert all(
        e["analyzer_id"] == "slow"
        and e["analyzer_version"] == analyzer.analyzer_version
        for e in events
    )


@pytest.mark.asyncio
async def test_job_logs_version_without_creating_analyzer(caplog):
    app, jobs, _ = setup_jobs(1, concurrency_limit=1)
    calls = []

    def broken_factory():
        calls.append("create")
        raise RuntimeError("Ошибка фабрики")

    app.analysis_service.registry.register("broken", broken_factory, version="2.3")
    caplog.set_level("INFO", logger="uvicorn.error.jobs")
    async with jobs:
        cancelled = await jobs.submit("s0", "broken", CONTEXT)
        await jobs.cancel(cancelled.job_id)
        assert not calls
        failed = await jobs.submit("s0", "broken", CONTEXT)
        await wait_for_status(jobs, failed, "failed")
        missing = await jobs.submit("s0", "unknown", CONTEXT)
        await wait_for_status(jobs, missing, "failed")

    assert calls == ["create"]
    events = [
        json.loads(r.message) for r in caplog.records if r.name == "uvicorn.error.jobs"
    ]
    for job, version, statuses in [
        (cancelled, "2.3", ["queued", "cancelled"]),
        (failed, "2.3", ["queued", "running", "failed"]),
        (missing, None, ["queued", "running", "failed"]),
    ]:
        records = [e for e in events if e["job_id"] == job.job_id]
        assert [e["status"] for e in records] == statuses
        assert all(e["analyzer_version"] == version for e in records)
