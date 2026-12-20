from collections import Counter
from datetime import datetime
from typing import Protocol

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from school_lab.db.models import AttemptRow, JobRow, ReportRow
from school_lab.db.session import SessionFactory
from school_lab.errors import InvalidJobTransition, JobNotFoundError
from school_lab.jobs import transitions
from school_lab.jobs.models import (
    AnalysisJob,
    JobAttempt,
    JobAttemptRecord,
    JobRecord,
    JobSummary,
    utc_timestamp,
)
from school_lab.models import AnalysisReport, ReportPayload


class JobRepository(Protocol):
    async def add(self, job: AnalysisJob) -> None: ...

    async def get(self, job_id: str) -> AnalysisJob | None: ...

    async def start_attempt(self, job_id: str) -> tuple[AnalysisJob, JobAttempt]: ...

    async def requeue(
        self, job_id: str, attempt_no: int, error_code: str
    ) -> AnalysisJob: ...

    async def fail(
        self,
        job_id: str,
        error_code: str,
        *,
        attempt_no: int | None = None,
        timed_out: bool = False,
    ) -> AnalysisJob: ...

    async def cancel(self, job_id: str) -> AnalysisJob: ...

    async def complete(
        self, job_id: str, attempt_no: int, report: AnalysisReport
    ) -> tuple[AnalysisJob, AnalysisReport]: ...

    async def get_report(self, job_id: str) -> AnalysisReport | None: ...

    async def get_by_key(self, key: str) -> AnalysisJob | None: ...

    async def next_run_number(self, parameters: tuple[str, str, str]) -> int: ...

    async def list_reports(self, submission_id: str) -> list[AnalysisReport]: ...

    async def pending(self) -> list[AnalysisJob]: ...

    async def attempts(self, job_id: str) -> list[JobAttempt]: ...

    async def summary(self) -> JobSummary: ...


class InMemoryJobRepository:
    def __init__(self) -> None:
        self._history: dict[str, list[JobAttempt]] = {}
        self._jobs: dict[str, AnalysisJob] = {}
        self._reports: dict[str, AnalysisReport] = {}

    def _load(self, job_id: str) -> tuple[AnalysisJob, JobAttempt | None]:
        if job_id not in self._jobs:
            raise JobNotFoundError(job_id)
        history = self._history[job_id]
        return self._jobs[job_id], history[-1] if history else None

    def _save(self, job: AnalysisJob, attempt: JobAttempt | None) -> None:
        self._jobs[job.job_id] = job
        if attempt is None:
            return
        history = self._history[job.job_id]
        if attempt.status == "running":
            history.append(attempt)
        else:
            history[-1] = attempt

    async def add(self, job: AnalysisJob) -> None:
        transitions.check_new_job(job)
        if job.job_id in self._jobs or await self.get_by_key(job.idempotency_key):
            raise ValueError("ID и ключ задания должны быть уникальны")
        self._jobs[job.job_id] = job
        self._history[job.job_id] = []

    async def get(self, job_id: str) -> AnalysisJob | None:
        return self._jobs.get(job_id)

    async def attempts(self, job_id: str) -> list[JobAttempt]:
        return self._history.get(job_id, []).copy()

    async def start_attempt(self, job_id: str) -> tuple[AnalysisJob, JobAttempt]:
        job, last = self._load(job_id)
        running, attempt = transitions.start_attempt(job, last, utc_timestamp())
        self._save(running, attempt)
        return running, attempt

    async def requeue(
        self, job_id: str, attempt_no: int, error_code: str
    ) -> AnalysisJob:
        job, last = self._load(job_id)
        queued, closed = transitions.requeue(
            job, last, utc_timestamp(), attempt_no=attempt_no, error_code=error_code
        )
        self._save(queued, closed)
        return queued

    async def fail(
        self,
        job_id: str,
        error_code: str,
        *,
        attempt_no: int | None = None,
        timed_out: bool = False,
    ) -> AnalysisJob:
        job, last = self._load(job_id)
        failed, closed = transitions.fail(
            job,
            last,
            utc_timestamp(),
            attempt_no=attempt_no,
            error_code=error_code,
            timed_out=timed_out,
        )
        self._save(failed, closed)
        return failed

    async def cancel(self, job_id: str) -> AnalysisJob:
        job, last = self._load(job_id)
        cancelled, closed = transitions.cancel(job, last, utc_timestamp())
        self._save(cancelled, closed)
        return cancelled

    async def complete(
        self, job_id: str, attempt_no: int, report: AnalysisReport
    ) -> tuple[AnalysisJob, AnalysisReport]:
        job, last = self._load(job_id)
        transitions.check_report(job, report)
        if job.status == "succeeded":
            return job, self._reports[job_id]
        finished, closed = transitions.complete(
            job, last, utc_timestamp(), attempt_no=attempt_no
        )
        self._save(finished, closed)
        self._reports[job_id] = report
        return finished, report

    async def get_report(self, job_id: str) -> AnalysisReport | None:
        return self._reports.get(job_id)

    async def get_by_key(self, key: str) -> AnalysisJob | None:
        return next(
            (job for job in self._jobs.values() if job.idempotency_key == key), None
        )

    async def next_run_number(self, parameters: tuple[str, str, str]) -> int:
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

    async def pending(self) -> list[AnalysisJob]:
        return [j for j in self._jobs.values() if j.status in ("queued", "running")]

    async def summary(self) -> JobSummary:
        attempts = [a for history in self._history.values() for a in history]
        durations = [
            (
                datetime.fromisoformat(a.finished_at)
                - datetime.fromisoformat(a.started_at)
            ).total_seconds()
            * 1000
            for a in attempts
            if a.finished_at
        ]
        total = sum(durations)
        return JobSummary(
            statuses=dict(Counter(j.status for j in self._jobs.values())),
            total_ms=round(total, 2),
            average_ms=round(total / len(durations), 2) if durations else 0.0,
            retries=sum(a.attempt_no > 1 for a in attempts),
        )


class PostgresJobRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self.sessions = sessions

    @staticmethod
    async def _load_for_update(
        session: AsyncSession, job_id: str
    ) -> tuple[AnalysisJob, JobAttempt | None]:
        row = await session.get(JobRow, job_id, with_for_update=True)
        if row is None:
            raise JobNotFoundError(job_id)
        last_row = await session.scalar(
            select(AttemptRow)
            .where(AttemptRow.job_id == row.job_id)
            .order_by(AttemptRow.attempt_no.desc())
            .limit(1)
        )
        job = JobRecord.model_validate(row).to_domain()
        last = (
            JobAttemptRecord.model_validate(last_row).to_domain()
            if last_row is not None
            else None
        )
        return job, last

    @staticmethod
    async def _save(
        session: AsyncSession,
        job: AnalysisJob,
        attempt: JobAttempt | None,
    ) -> None:
        record = JobRecord.model_validate(job)
        await session.execute(
            update(JobRow)
            .where(JobRow.job_id == job.job_id)
            .values(
                status=record.status,
                started_at=record.started_at,
                finished_at=record.finished_at,
                error_code=record.error_code,
            )
        )
        if attempt is None:
            return

        attempt_record = JobAttemptRecord.model_validate(attempt)
        if attempt.status == "running":
            session.add(AttemptRow(**attempt_record.model_dump()))
            return

        closed = await session.scalar(
            update(AttemptRow)
            .where(
                AttemptRow.job_id == job.job_id,
                AttemptRow.attempt_no == attempt.attempt_no,
                AttemptRow.status == "running",
            )
            .values(
                status=attempt_record.status,
                finished_at=attempt_record.finished_at,
                error_code=attempt_record.error_code,
            )
            .returning(AttemptRow.attempt_no)
        )
        if closed is None:
            raise InvalidJobTransition("Не найдена активная попытка для завершения")

    async def add(self, job: AnalysisJob) -> None:
        transitions.check_new_job(job)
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

    async def next_run_number(self, parameters: tuple[str, str, str]) -> int:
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

    async def start_attempt(self, job_id: str) -> tuple[AnalysisJob, JobAttempt]:
        async with self.sessions.begin() as session:
            job, last = await self._load_for_update(session, job_id)
            running, attempt = transitions.start_attempt(job, last, utc_timestamp())
            await self._save(session, running, attempt)
        return running, attempt

    async def requeue(
        self, job_id: str, attempt_no: int, error_code: str
    ) -> AnalysisJob:
        async with self.sessions.begin() as session:
            job, last = await self._load_for_update(session, job_id)
            queued, closed = transitions.requeue(
                job,
                last,
                utc_timestamp(),
                attempt_no=attempt_no,
                error_code=error_code,
            )
            await self._save(session, queued, closed)
        return queued

    async def fail(
        self,
        job_id: str,
        error_code: str,
        *,
        attempt_no: int | None = None,
        timed_out: bool = False,
    ) -> AnalysisJob:
        async with self.sessions.begin() as session:
            job, last = await self._load_for_update(session, job_id)
            failed, closed = transitions.fail(
                job,
                last,
                utc_timestamp(),
                attempt_no=attempt_no,
                error_code=error_code,
                timed_out=timed_out,
            )
            await self._save(session, failed, closed)
        return failed

    async def cancel(self, job_id: str) -> AnalysisJob:
        async with self.sessions.begin() as session:
            job, last = await self._load_for_update(session, job_id)
            cancelled, closed = transitions.cancel(job, last, utc_timestamp())
            await self._save(session, cancelled, closed)
        return cancelled

    async def complete(
        self, job_id: str, attempt_no: int, report: AnalysisReport
    ) -> tuple[AnalysisJob, AnalysisReport]:
        async with self.sessions.begin() as session:
            job, last = await self._load_for_update(session, job_id)
            transitions.check_report(job, report)
            if job.status == "succeeded":
                payload = await session.scalar(
                    select(ReportRow.payload).where(ReportRow.job_id == job_id)
                )
                return job, ReportPayload.model_validate(payload).to_domain()
            finished, closed = transitions.complete(
                job, last, utc_timestamp(), attempt_no=attempt_no
            )
            await self._save(session, finished, closed)
            session.add(
                ReportRow(
                    report_id=report.report_id,
                    job_id=job_id,
                    payload=ReportPayload(root=report).model_dump(mode="json"),
                )
            )
        return finished, report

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

    async def pending(self) -> list[AnalysisJob]:
        async with self.sessions() as session:
            rows = await session.scalars(
                select(JobRow)
                .where(JobRow.status.in_(("queued", "running")))
                .order_by(JobRow.created_at, JobRow.job_id)
            )
            return [JobRecord.model_validate(row).to_domain() for row in rows]

    async def attempts(self, job_id: str) -> list[JobAttempt]:
        async with self.sessions() as session:
            rows = await session.scalars(
                select(AttemptRow)
                .where(AttemptRow.job_id == job_id)
                .order_by(AttemptRow.attempt_no)
            )
            return [JobAttemptRecord.model_validate(row).to_domain() for row in rows]

    async def summary(self) -> JobSummary:
        async with self.sessions() as session:
            counts = await session.execute(
                select(JobRow.status, func.count()).group_by(JobRow.status)
            )
            duration = (
                func.extract("epoch", AttemptRow.finished_at - AttemptRow.started_at)
                * 1000
            )
            total, average, retries = (
                await session.execute(
                    select(
                        func.sum(duration),
                        func.avg(duration),
                        func.count().filter(AttemptRow.attempt_no > 1),
                    )
                )
            ).one()
            return JobSummary(
                statuses=dict(counts.all()),
                total_ms=round(float(total or 0), 2),
                average_ms=round(float(average or 0), 2),
                retries=retries,
            )
