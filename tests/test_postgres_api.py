import asyncio
import os
from contextlib import asynccontextmanager
from dataclasses import replace
from threading import get_ident
from uuid import uuid4

import pytest
import pytest_asyncio
from dotenv import dotenv_values
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from test_job_executor import SlowAnalyzer

from school_lab.api.app import create_app
from school_lab.api.auth import Principal
from school_lab.db.models import DecisionRow, JobRow, ReportRow, SubmissionRow
from school_lab.db.session import connect, connect_sync
from school_lab.dto import SubmissionInput
from school_lab.errors import SubmissionError
from school_lab.jobs.models import AnalysisJob, utc_timestamp
from school_lab.jobs.repository import PostgresJobRepository
from school_lab.models import AnalysisReport
from school_lab.repositories import (
    PostgresSubmissionRepository,
    SyncPostgresSubmissionRepository,
)
from school_lab.services import AnalysisService, AsyncSubmissionService

URL = os.getenv("TEST_DATABASE_URL") or dotenv_values(".env").get("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not URL, reason="Требуется TEST_DATABASE_URL"),
]
TOKENS = {
    "a": Principal("student-001", "student"),
    "b": Principal("student-002", "student"),
    "t": Principal("teacher", "teacher", ("assignment-01",)),
    "u": Principal("teacher2", "teacher", ("assignment-02",)),
}


@pytest_asyncio.fixture
async def sample(payload):
    sid = str(uuid4())
    payload["submission_id"] = sid
    yield payload
    engine, sessions = connect(URL)
    try:
        async with sessions.begin() as session:
            ids = [sid, sid + "-other"]
            jobs = select(JobRow.job_id).where(JobRow.submission_id.in_(ids))
            reports = select(ReportRow.report_id).where(ReportRow.job_id.in_(jobs))
            await session.execute(
                delete(DecisionRow).where(DecisionRow.report_id.in_(reports))
            )
            await session.execute(delete(ReportRow).where(ReportRow.job_id.in_(jobs)))
            await session.execute(delete(JobRow).where(JobRow.submission_id.in_(ids)))
            await session.execute(
                delete(SubmissionRow).where(SubmissionRow.submission_id.in_(ids))
            )
    finally:
        await engine.dispose()


def headers(token):
    return {"Authorization": f"Bearer {token}"}


async def wait_ready(api):
    async with asyncio.timeout(4):
        while (await api.get("/health/ready")).status_code != 200:
            await asyncio.sleep(0.01)


@asynccontextmanager
async def client(*, wait_for_recovery=True, **kwargs):
    app = create_app(url=URL, tokens=TOKENS, **kwargs)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api,
    ):
        if wait_for_recovery:
            await wait_ready(api)
        yield api


async def test_services_live_for_one_application_lifespan():
    app = create_app(url=URL, tokens=TOKENS)
    async with app.router.lifespan_context(app):
        jobs = app.state.jobs
        assert jobs.ready
        async with asyncio.timeout(4):
            while not app.state.initialized:
                await asyncio.sleep(0.01)
    assert not jobs.ready

    async with app.router.lifespan_context(app):
        assert app.state.jobs is not jobs
        assert app.state.jobs.ready
    assert not app.state.jobs.ready


async def test_storage_rollback_and_recovery(sample):
    engine, sessions = connect(URL)
    repo = PostgresSubmissionRepository(sessions)
    service = AsyncSubmissionService(repo)
    jobs = PostgresJobRepository(sessions)
    item = SubmissionInput.model_validate(
        dict(sample, code="  x = 1  \r\n\n")
    ).to_domain()
    sid = item.submission_id
    try:
        assert await service.get(sid) is None
        receipt = await service.accept(item)
        assert receipt.status == "accepted"
        assert await service.get(sid) == item
        assert (await service.accept(item)).status == "duplicate"
        with pytest.raises(SubmissionError):
            await service.accept(replace(item, code="changed"))
        other = replace(
            item, submission_id=sid + "-other", assignment_id="assignment-02"
        )
        sync_engine, sync_sessions = connect_sync(URL)
        try:
            sync_repo = SyncPostgresSubmissionRepository(sync_sessions)
            assert await asyncio.to_thread(sync_repo.add_if_absent, other) is None
            assert await asyncio.to_thread(sync_repo.add_if_absent, other) == other
        finally:
            await asyncio.to_thread(sync_engine.dispose)
        assert await repo.get(other.submission_id) == other
        assert item in await repo.list_by_assignment(item.assignment_id)
        assert item not in await repo.list_by_assignment("assignment-02")
        now = utc_timestamp()
        first = AnalysisJob(
            sid, sid, receipt.content_hash, "length", "config", "queued", 1, now, sid
        )
        await jobs.add(first)
        with pytest.raises(ValueError):
            await jobs.fail(sid, "timeout", timed_out=True)
        running, attempt = await jobs.start_attempt(sid)
        assert running == replace(
            first, status="running", started_at=attempt.started_at
        )
        report = AnalysisReport(
            sid, sid, receipt.content_hash, "length", "1", "config", (), now, False
        )
        with pytest.raises(TypeError):
            await jobs.complete(sid, 1, None)
        with pytest.raises(ValueError):
            await jobs.complete(
                sid, 1, replace(report, submission_id=other.submission_id)
            )
        assert await jobs.get(sid) == running
        assert await jobs.get_report(sid) is None
        await jobs.complete(sid, 1, report)
        done = await jobs.get(sid)
        assert await jobs.attempts(sid) == [
            replace(attempt, status="succeeded", finished_at=done.finished_at)
        ]
        with pytest.raises(ValueError):
            await jobs.start_attempt(sid)
        second = replace(
            first, job_id=sid + "2", idempotency_key=sid + "2", attempt_no=2
        )
        await jobs.add(second)
        active, active_attempt = await jobs.start_attempt(second.job_id)
        with pytest.raises(IntegrityError):
            await jobs.complete(active.job_id, 1, report)
        assert await jobs.get(active.job_id) == active
        assert await jobs.attempts(active.job_id) == [active_attempt]
        assert await jobs.get_report(active.job_id) is None
        queued = replace(
            first, job_id=sid + "3", idempotency_key=sid + "3", attempt_no=3
        )
        await jobs.add(queued)
    finally:
        await engine.dispose()
    async with client() as api:
        for job in [active, queued]:
            result = (await api.get("/jobs/" + job.job_id, headers=headers("a"))).json()
            assert (
                result["status"] == "failed"
                and result["error_code"] == "context_mismatch"
                and result["finished_at"]
            )
        assert (await api.get("/jobs/" + sid, headers=headers("a"))).json()[
            "status"
        ] == "succeeded"
        assert (
            await api.get(f"/submissions/{sid}/reports", headers=headers("a"))
        ).json()[0]["report_id"] == sid


async def wait_success(api, path):
    async with asyncio.timeout(5):
        while True:
            result = await api.get(path, headers=headers("a"))
            assert result.status_code == 200
            if result.json()["status"] not in ("queued", "running"):
                assert result.json()["status"] == "succeeded"
                return


@pytest.mark.parametrize("submission_id", ["group/s1", ".", "..", "s" * 256])
async def test_http_rejects_invalid_submission_id(payload, submission_id):
    async with client() as api:
        response = await api.post(
            "/submissions",
            headers=headers("a"),
            json=dict(payload, submission_id=submission_id),
        )
        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"] == ["body", "submission_id"]


async def test_http_idempotency_key_length(sample):
    sid = sample["submission_id"]
    path = f"/submissions/{sid}/analysis"
    body = {"analyzer_id": "length", "idempotency_key": sid.ljust(255, "x")}
    async with client() as api:
        api.headers.update(headers("a"))
        assert (await api.post("/submissions", json=sample)).status_code == 201
        invalid = await api.post(path, json=dict(body, idempotency_key="x" * 256))
        assert invalid.status_code == 422
        assert invalid.json()["detail"][0]["loc"] == ["body", "idempotency_key"]
        accepted = await api.post(path, json=body)
        assert accepted.status_code == 202
        await wait_success(api, "/jobs/" + accepted.json()["job_id"])


async def test_http_access_and_history(sample):
    sid = sample["submission_id"]
    path = f"/submissions/{sid}/analysis"
    reports = f"/submissions/{sid}/reports"
    body = {"analyzer_id": "length", "idempotency_key": sid}
    async with client() as api:
        invalid = await api.post(
            "/submissions", headers=headers("a"), json=dict(sample, code="x\x00")
        )
        assert invalid.status_code == 422
        assert (await api.get(reports)).status_code == 401
        assert (await api.get(reports, headers=headers("invalid"))).status_code == 401
        for token, code in [("b", 403), ("t", 403), ("a", 201), ("a", 200)]:
            assert (
                await api.post("/submissions", headers=headers(token), json=sample)
            ).status_code == code
        assert (
            await api.post(
                "/submissions", headers=headers("a"), json=dict(sample, text="changed")
            )
        ).status_code == 409
        conflict = await api.post(
            "/submissions",
            headers=headers("b"),
            json=dict(sample, student_id="student-002"),
        )
        assert conflict.status_code == 409
        assert conflict.json() == {"detail": "conflict"}
        other = dict(sample, submission_id=sid + "-other", student_id="student-002")
        assert (
            await api.post("/submissions", headers=headers("b"), json=other)
        ).status_code == 201
        assert (await api.post(path, json={}, headers=headers("a"))).status_code == 422
        extra_assignment = await api.post(
            path, json=dict(body, assignment_id="assignment-02"), headers=headers("a")
        )
        assert extra_assignment.status_code == 422
        assert extra_assignment.json()["detail"][0]["type"] == "extra_forbidden"
        results = await asyncio.gather(
            *(api.post(path, json=body, headers=headers(t)) for t in ("a", "t"))
        )
        assert all(r.status_code == 202 for r in results)
        assert results[0].json()["job_id"] == results[1].json()["job_id"]
        job = "/jobs/" + results[0].json()["job_id"]
        await wait_success(api, job)
        for token in ("b", "u"):
            h = headers(token)
            assert (await api.get(job, headers=h)).status_code == 404
            assert (await api.post(job + "/cancel", headers=h)).status_code == 404
            assert (await api.get(reports, headers=h)).status_code == 404
            assert (await api.post(path, headers=h, json=body)).status_code == 404
        conflict = await api.post(
            f"/submissions/{sid}-other/analysis", json=body, headers=headers("b")
        )
        assert conflict.status_code == 409 and "job_id" not in conflict.text
        body["analyzer_id"] = "token-jaccard"
        assert (
            await api.post(path, json=body, headers=headers("t"))
        ).status_code == 409
        body["idempotency_key"] = sid + "2"
        result = await api.post(path, json=body, headers=headers("t"))
        await wait_success(api, "/jobs/" + result.json()["job_id"])
    async with client() as api:
        student = await api.get(reports, headers=headers("a"))
        teacher = await api.get(reports, headers=headers("t"))
        assert student.json() == teacher.json()
        assert len(student.json()) == 2
        assert other["submission_id"] in student.text


async def test_http_cancellation_and_queue(sample, monkeypatch):
    sid = sample["submission_id"]
    slow = SlowAnalyzer()
    slow.blocked.add(sid)
    event_loop_thread = get_ident()

    def run(service, submission_id, analyzer_id, context):
        assert isinstance(service.repository, SyncPostgresSubmissionRepository)
        assert get_ident() != event_loop_thread
        submission = service.repository.get(submission_id)
        assert submission is not None
        return slow.analyze(submission, context)

    monkeypatch.setattr(AnalysisService, "run", run)
    async with client(concurrency_limit=1, queue_limit=1) as api:
        api.headers.update(headers("a"))
        await api.post("/submissions", json=sample)

        async def submit(key):
            return await api.post(
                f"/submissions/{sid}/analysis",
                json={"analyzer_id": "length", "idempotency_key": sid + key},
            )

        try:
            active = await submit("1")
            await asyncio.wait_for(slow.started.get(), 3)
            queued = await submit("2")
            assert (await submit("3")).status_code == 429
            assert (await submit("1")).json()["job_id"] == active.json()["job_id"]
            for result, started in [(queued, False), (active, True)]:
                cancelled = (
                    await api.post("/jobs/" + result.json()["job_id"] + "/cancel")
                ).json()
                assert cancelled["status"] == "cancelled"
                assert bool(cancelled["started_at"]) == started
        finally:
            slow.release.set()
    assert slow.calls == [sid]


@pytest.mark.parametrize("committed", [False, True])
async def test_crash_and_restart(sample, monkeypatch, committed):
    sid = sample["submission_id"]
    path = f"/submissions/{sid}/analysis"
    body = {"analyzer_id": "length", "idempotency_key": sid}
    crashed = asyncio.Event()
    results = []
    complete = PostgresJobRepository.complete

    async def crash(self, job_id, attempt_no, report):
        results.append(report)
        if committed:
            await complete(self, job_id, attempt_no, report)
        crashed.set()
        raise RuntimeError("simulated crash")

    with monkeypatch.context() as patch:
        patch.setattr(PostgresJobRepository, "complete", crash)
        async with client() as api:
            api.headers.update(headers("a"))
            await api.post("/submissions", json=sample)
            job_id = (await api.post(path, json=body)).json()["job_id"]
            await asyncio.wait_for(crashed.wait(), 3)
            state = (await api.get("/jobs/" + job_id)).json()
            assert state["status"] == ("succeeded" if committed else "running")
    async with client() as api:
        await wait_success(api, "/jobs/" + job_id)
        assert (await api.post(path, json=body, headers=headers("a"))).json()[
            "job_id"
        ] == job_id
    engine, sessions = connect(URL)
    try:
        repo = PostgresJobRepository(sessions)
        reports = await repo.list_reports(sid)
        assert len(reports) == 1
        assert (reports[0] == results[0]) == committed
        assert await repo.complete(job_id, 1, results[0]) == (
            await repo.get(job_id),
            reports[0],
        )
        history = await repo.attempts(job_id)
        assert [a.error_code for a in history] == (
            [None] if committed else ["interrupted", None]
        )
        assert all(a.finished_at for a in history)
        assert len(await repo.list_reports(sid)) == 1
        assert (await repo.summary())["statuses"]["succeeded"] >= 1
    finally:
        await engine.dispose()


async def test_unavailable_database_at_startup(caplog):
    app = create_app(url="postgresql+asyncpg://127.0.0.1:1/school_test", tokens=TOKENS)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api,
    ):
        async with asyncio.timeout(4):
            while "db_unavailable" not in caplog.text:
                await asyncio.sleep(0.01)
        assert (await api.get("/health/live")).status_code == 200
        assert (await api.get("/health/ready")).status_code == 503
        assert (
            await api.post(
                "/submissions/s/analysis",
                headers=headers("a"),
                json={"analyzer_id": "length", "idempotency_key": "key"},
            )
        ).status_code == 503


async def test_readiness_recovers(monkeypatch):
    pending = PostgresJobRepository.pending
    attempted = asyncio.Event()

    async def unavailable(self):
        attempted.set()
        raise ConnectionRefusedError

    monkeypatch.setattr(PostgresJobRepository, "pending", unavailable)
    async with client(wait_for_recovery=False) as api:
        await asyncio.wait_for(attempted.wait(), 2)
        assert (await api.get("/health/live")).status_code == 200
        assert (await api.get("/health/ready")).status_code == 503
        monkeypatch.setattr(PostgresJobRepository, "pending", pending)
        await wait_ready(api)


async def test_background_recovery_allows_submissions_but_blocks_job_changes(
    sample, monkeypatch
):
    sid = sample["submission_id"]
    path = f"/submissions/{sid}/analysis"
    body = {"analyzer_id": "length", "idempotency_key": sid}
    async with client() as api:
        api.headers.update(headers("a"))
        assert (await api.post("/submissions", json=sample)).status_code == 201
        job_path = "/jobs/" + (await api.post(path, json=body)).json()["job_id"]
        await wait_success(api, job_path)

    pending = PostgresJobRepository.pending
    started = asyncio.Event()
    release = asyncio.Event()

    async def blocked(self):
        started.set()
        await release.wait()
        return await pending(self)

    monkeypatch.setattr(PostgresJobRepository, "pending", blocked)
    async with asyncio.timeout(5), client(wait_for_recovery=False) as api:
        api.headers.update(headers("a"))
        await started.wait()
        assert (await api.get("/health/live")).status_code == 200
        assert (await api.get("/health/ready")).status_code == 503
        assert (await api.get(job_path)).status_code == 200
        assert (await api.get(f"/submissions/{sid}/reports")).status_code == 200
        other = dict(sample, submission_id=sid + "-other")
        assert (await api.post("/submissions", json=other)).status_code == 201
        assert (await api.post("/submissions", json=sample)).status_code == 200
        assert (await api.post(path, json=body)).status_code == 503
        assert (await api.post(job_path + "/cancel")).status_code == 503
        release.set()
        await wait_ready(api)
        assert (await api.post("/submissions", json=sample)).status_code == 200
        assert (await api.post(path, json=body)).status_code == 202
        assert (await api.post(job_path + "/cancel")).status_code == 200


async def test_permanent_recovery_failure_stays_unready(monkeypatch, caplog):
    attempted = asyncio.Event()

    async def broken(self):
        attempted.set()
        raise ValueError("private-detail")

    monkeypatch.setattr(PostgresJobRepository, "pending", broken)
    async with client(wait_for_recovery=False) as api:
        await asyncio.wait_for(attempted.wait(), 2)
        assert (await api.get("/health/live")).status_code == 200
        assert (await api.get("/health/ready")).status_code == 503
        assert "recovery_failed" in caplog.text
        assert "ValueError" in caplog.text
        assert "private-detail" not in caplog.text


async def test_commit_rollback_then_retry(sample):
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    sid = sample["submission_id"]
    attempted = []

    def fail_first_commit(session):
        for row in session.new:
            if isinstance(row, ReportRow) and row.payload["submission_id"] == sid:
                attempted.append(row.report_id)
                if len(attempted) == 1:
                    raise ConnectionError("commit interrupted")

    event.listen(Session, "before_commit", fail_first_commit)
    try:
        async with client() as api:
            api.headers.update(headers("a"))
            await api.post("/submissions", json=sample)
            response = await api.post(
                f"/submissions/{sid}/analysis",
                json={"analyzer_id": "length", "idempotency_key": sid},
            )
            await wait_success(api, "/jobs/" + response.json()["job_id"])
            reports = (await api.get(f"/submissions/{sid}/reports")).json()
            assert len(reports) == 1
            assert attempted == [reports[0]["report_id"]] * 2
    finally:
        event.remove(Session, "before_commit", fail_first_commit)


async def test_shutdown_handles_unavailable_database(monkeypatch, caplog):
    async def unavailable(self):
        raise ConnectionError("private-detail")

    async with client():
        monkeypatch.setattr(PostgresJobRepository, "summary", unavailable)

    assert "summary_failed" in caplog.text
    assert "ConnectionError" in caplog.text
    assert "private-detail" not in caplog.text


async def test_decision_history(sample):
    sid = sample["submission_id"]
    async with client() as api:
        api.headers.update(headers("a"))
        assert (await api.post("/submissions", json=sample)).status_code == 201
        job = await api.post(
            f"/submissions/{sid}/analysis",
            json={"analyzer_id": "template", "idempotency_key": sid},
        )
        await wait_success(api, "/jobs/" + job.json()["job_id"])
        report = (await api.get(f"/submissions/{sid}/reports")).json()[0]
        path = f"/reports/{report['report_id']}/decisions"
        api.headers.pop("Authorization")
        for token in ("a", "t"):
            response = await api.get(path, headers=headers(token))
            assert response.status_code == 200 and response.json() == []
        body = {"outcome": "no_issue"}
        for auth, read, write in [
            ({}, 401, 401),
            (headers("invalid"), 401, 401),
            (headers("a"), 200, 403),
            (headers("b"), 404, 403),
            (headers("u"), 404, 404),
        ]:
            assert (await api.get(path, headers=auth)).status_code == read
            assert (await api.post(path, headers=auth, json=body)).status_code == write
        api.headers.update(headers("t"))
        missing = f"/reports/{uuid4()}/decisions"
        assert (await api.get(missing)).status_code == 404
        assert (await api.post(missing, json=body)).status_code == 404
        violation = {"outcome": "policy_violation"}
        for invalid in [
            {"outcome": "other"},
            dict(body, teacher_id="other"),
            violation,
            *(dict(violation, rationale=value) for value in (None, "", " \t\n")),
        ]:
            assert (await api.post(path, json=invalid)).status_code == 422
        records = []
        for outcome, rationale in [
            ("needs_clarification", "Поясните цикл"),
            ("no_issue", "Пояснение принято"),
        ]:
            result = await api.post(
                path, json={"outcome": outcome, "rationale": rationale}
            )
            assert result.status_code == 201
            row = result.json()
            assert (
                row["teacher_id"] == "teacher"
                and row["report_id"] == report["report_id"]
            )
            assert row["outcome"] == outcome and row["rationale"] == rationale
            assert row["created_at"] and row["decision_id"]
            records.append(row)
        assert records[0]["decision_id"] != records[1]["decision_id"]
        assert records[0]["created_at"] <= records[1]["created_at"]
        await check_history(api, path, records)
    async with client() as api:
        await check_history(api, path, records)
        result = await api.post(
            path,
            headers=headers("t"),
            json=dict(violation, rationale="Нарушен пункт 1"),
        )
        assert result.status_code == 201
        assert result.json()["outcome"] == "policy_violation"
        assert (
            await api.post(path, headers=headers("t"), json=body)
        ).status_code == 201


async def check_history(api, path, records):
    assert (await api.get(path, headers=headers("t"))).json() == records
    assert (await api.get(path, headers=headers("a"))).json() == [
        {key: value for key, value in row.items() if key != "teacher_id"}
        for row in records
    ]
