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
from school_lab.db.models import JobRow, ReportRow, SubmissionRow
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
            await session.execute(delete(ReportRow).where(ReportRow.job_id.in_(jobs)))
            await session.execute(delete(JobRow).where(JobRow.submission_id.in_(ids)))
            await session.execute(
                delete(SubmissionRow).where(SubmissionRow.submission_id.in_(ids))
            )
    finally:
        await engine.dispose()


def headers(token):
    return {"Authorization": f"Bearer {token}"}


@asynccontextmanager
async def client(**kwargs):
    app = create_app(url=URL, tokens=TOKENS, **kwargs)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api,
    ):
        yield api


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
        receipt = await service.accept(item)
        assert receipt.status == "accepted"
        assert await repo.get(sid) == item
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
            await jobs.update(replace(first, status="timed_out"))
        running = replace(first, status="running", started_at=now)
        await jobs.update(running)
        done = replace(running, status="succeeded", finished_at=now)
        report = AnalysisReport(
            sid, sid, receipt.content_hash, "length", "1", "config", (), now, False
        )
        with pytest.raises(TypeError):
            await jobs.complete(done, None)
        with pytest.raises(ValueError):
            await jobs.complete(
                done, replace(report, submission_id=other.submission_id)
            )
        assert await jobs.get(sid) == running
        assert await jobs.get_report(sid) is None
        await jobs.complete(done, report)
        with pytest.raises(ValueError):
            await jobs.update(running)
        second = replace(
            first, job_id=sid + "2", idempotency_key=sid + "2", attempt_no=2
        )
        await jobs.add(second)
        active = replace(second, status="running", started_at=now)
        await jobs.update(active)
        # Повтор первичного ключа отчёта вызывает ошибку внутри транзакции.
        with pytest.raises(IntegrityError):
            await jobs.complete(
                replace(active, status="succeeded", finished_at=now), report
            )
        assert await jobs.get(active.job_id) == active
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
                and result["error_code"] == "interrupted"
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
