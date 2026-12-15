from dataclasses import replace
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from school_lab.db.models import JobRow, ReportRow
from school_lab.db.session import SessionFactory
from school_lab.errors import JobNotFoundError
from school_lab.jobs.models import AnalysisJob, JobRecord, utc_timestamp
from school_lab.models import AnalysisReport, ReportPayload


class JobRepository(Protocol):
    async def add(self, job: AnalysisJob) -> None: ...

    async def get(self, job_id: str) -> AnalysisJob | None: ...

    async def update(self, job: AnalysisJob) -> None: ...

    async def complete(self, job: AnalysisJob, report: AnalysisReport) -> None: ...

    async def get_report(self, job_id: str) -> AnalysisReport | None: ...

    async def get_by_key(self, key: str) -> AnalysisJob | None: ...

    async def next_attempt(self, parameters: tuple[str, str, str]) -> int: ...

    async def list_reports(self, submission_id: str) -> list[AnalysisReport]: ...

    async def recover(self) -> None: ...


def check_transition(previous: AnalysisJob | None, job: AnalysisJob) -> None:
    if previous is None:
        raise JobNotFoundError(job.job_id)
    transitions = {
        "queued": ("running", "cancelled"),
        "running": ("succeeded", "failed", "timed_out", "cancelled"),
    }
    if job.status not in transitions.get(previous.status, ()):
        raise ValueError(
            f"Недопустимый переход статусов {previous.status} -> {job.status}"
        )
    expected_job = replace(
        previous,
        status=job.status,
        started_at=job.started_at,
        finished_at=job.finished_at,
        error_code=job.error_code,
    )
    if job != expected_job:
        raise ValueError("Нельзя менять параметры задания")


def check_completion(job: AnalysisJob, report: AnalysisReport) -> None:
    if job.status != "succeeded":
        raise ValueError("Для сохранения отчёта требуется статус succeeded")
    if not isinstance(report, AnalysisReport):
        raise TypeError("Для успешного завершения требуется AnalysisReport")
    if (
        report.submission_id != job.submission_id
        or report.submission_hash != job.submission_hash
        or report.analyzer_id != job.analyzer_id
        or report.config_hash != job.config_hash
    ):
        raise ValueError("Отчёт не соответствует параметрам задания")


class InMemoryJobRepository:
    def __init__(self) -> None:
        self._jobs: dict[str, AnalysisJob] = {}
        self._reports: dict[str, AnalysisReport] = {}

    async def add(self, job: AnalysisJob) -> None:
        key_job = await self.get_by_key(job.idempotency_key)
        if job.status != "queued" or job.job_id in self._jobs or key_job:
            raise ValueError("Новое задание должно иметь уникальный ID и статус queued")
        self._jobs[job.job_id] = job

    async def get(self, job_id: str) -> AnalysisJob | None:
        return self._jobs.get(job_id)

    async def update(self, job: AnalysisJob) -> None:
        if job.status == "succeeded":
            raise ValueError("Статус succeeded сохраняется вместе с отчётом")
        check_transition(self._jobs.get(job.job_id), job)
        self._jobs[job.job_id] = job

    async def complete(self, job: AnalysisJob, report: AnalysisReport) -> None:
        check_completion(job, report)
        check_transition(self._jobs.get(job.job_id), job)
        self._reports[job.job_id] = report
        self._jobs[job.job_id] = job

    async def get_report(self, job_id: str) -> AnalysisReport | None:
        return self._reports.get(job_id)

    async def get_by_key(self, key: str) -> AnalysisJob | None:
        return next(
            (job for job in self._jobs.values() if job.idempotency_key == key), None
        )

    async def next_attempt(self, parameters: tuple[str, str, str]) -> int:
        return 1 + max(
            (
                job.attempt_no
                for job in self._jobs.values()
                if job.parameters == parameters
            ),
            default=0,
        )

    async def list_reports(self, submission_id: str) -> list[AnalysisReport]:
        return [
            self._reports[job.job_id]
            for job in self._jobs.values()
            if job.submission_id == submission_id and job.job_id in self._reports
        ]

    async def recover(self) -> None:
        for key, job in self._jobs.items():
            if job.status in ("queued", "running"):
                self._jobs[key] = replace(
                    job,
                    status="failed",
                    finished_at=utc_timestamp(),
                    error_code="interrupted",
                )


class PostgresJobRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self.sessions = sessions

    @staticmethod
    async def _apply_transition(session: AsyncSession, job: AnalysisJob) -> None:
        row = await session.get(JobRow, job.job_id, with_for_update=True)
        if row is None:
            raise JobNotFoundError(job.job_id)
        check_transition(JobRecord.model_validate(row).to_domain(), job)
        record = JobRecord.model_validate(job)
        row.status = record.status
        row.started_at = record.started_at
        row.finished_at = record.finished_at
        row.error_code = record.error_code

    async def add(self, job: AnalysisJob) -> None:
        if job.status != "queued":
            raise ValueError("Ожидается queued")
        async with self.sessions.begin() as session:
            record = JobRecord.model_validate(job)
            session.add(JobRow(**record.model_dump()))

    async def get(self, job_id: str) -> AnalysisJob | None:
        async with self.sessions() as session:
            row = await session.get(JobRow, job_id)
            return (
                JobRecord.model_validate(row).to_domain() if row is not None else None
            )

    async def get_by_key(self, key: str) -> AnalysisJob | None:
        async with self.sessions() as session:
            row = await session.scalar(
                select(JobRow).where(JobRow.idempotency_key == key)
            )
            return (
                JobRecord.model_validate(row).to_domain() if row is not None else None
            )

    async def next_attempt(self, parameters: tuple[str, str, str]) -> int:
        digest, analyzer, config = parameters
        async with self.sessions() as session:
            last = await session.scalar(
                select(func.max(JobRow.attempt_no)).where(
                    JobRow.submission_hash == digest,
                    JobRow.analyzer_id == analyzer,
                    JobRow.config_hash == config,
                )
            )
            return (last or 0) + 1

    async def update(self, job: AnalysisJob) -> None:
        if job.status == "succeeded":
            raise ValueError("Требуется отчёт")
        async with self.sessions.begin() as session:
            await self._apply_transition(session, job)

    async def complete(self, job: AnalysisJob, report: AnalysisReport) -> None:
        check_completion(job, report)
        async with self.sessions.begin() as session:
            await self._apply_transition(session, job)
            session.add(
                ReportRow(
                    report_id=report.report_id,
                    job_id=job.job_id,
                    payload=ReportPayload(root=report).model_dump(mode="json"),
                )
            )

    async def get_report(self, job_id: str) -> AnalysisReport | None:
        async with self.sessions() as session:
            value = await session.scalar(
                select(ReportRow.payload).where(ReportRow.job_id == job_id)
            )
            return (
                ReportPayload.model_validate(value).to_domain()
                if value is not None
                else None
            )

    async def list_reports(self, submission_id: str) -> list[AnalysisReport]:
        async with self.sessions() as session:
            rows = await session.scalars(
                select(ReportRow.payload)
                .join(JobRow)
                .where(JobRow.submission_id == submission_id)
                .order_by(JobRow.created_at, JobRow.job_id)
            )
            return [ReportPayload.model_validate(row).to_domain() for row in rows]

    async def recover(self) -> None:
        async with self.sessions.begin() as session:
            await session.execute(
                update(JobRow)
                .where(JobRow.status.in_(("queued", "running")))
                .values(
                    status="failed",
                    error_code="interrupted",
                    finished_at=datetime.now(UTC),
                )
            )
