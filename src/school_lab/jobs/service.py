import asyncio
from collections.abc import Iterable
from types import TracebackType
from typing import Self
from uuid import uuid4

from school_lab.errors import (
    ExecutorClosedError,
    IdempotencyConflict,
    JobNotFoundError,
)
from school_lab.hashing import stable_hash, submission_hash
from school_lab.jobs.executor import JobExecutor
from school_lab.jobs.models import AnalysisJob, JobSummary, utc_timestamp
from school_lab.jobs.repository import JobRepository
from school_lab.models import AnalysisContext, AnalysisReport
from school_lab.repositories import AsyncSubmissionRepository
from school_lab.services import AnalysisService


class JobService:
    def __init__(
        self,
        submissions: AsyncSubmissionRepository,
        repository: JobRepository,
        executor: JobExecutor,
    ) -> None:
        self._submissions = submissions
        self._lock = asyncio.Lock()
        self._repository = repository
        self._executor = executor

    @property
    def ready(self) -> bool:
        return self._executor.ready

    async def __aenter__(self) -> Self:
        await self._executor.__aenter__()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._executor.__aexit__(exc_type, exc, traceback)

    async def recover_jobs(self, contexts: Iterable[AnalysisContext]) -> None:
        if not self.ready:
            raise ExecutorClosedError("Для восстановления нужен запущенный исполнитель")

        by_hash = {
            stable_hash(context.config_payload()): context for context in contexts
        }
        pending = []
        for job in await self._repository.pending():
            context = by_hash.get(job.config_hash)
            if context is not None and not await self._matches_submission(job, context):
                context = None
            pending.append((job, context))

        await self._executor.recover(pending)

    async def _matches_submission(
        self, job: AnalysisJob, context: AnalysisContext
    ) -> bool:
        submission = await self._submissions.get(job.submission_id)
        return (
            submission is not None
            and submission.assignment_id == context.assignment.assignment_id
            and submission_hash(submission) == job.submission_hash
        )

    async def submit(
        self,
        submission_id: str,
        analyzer_id: str,
        context: AnalysisContext,
        idempotency_key: str | None = None,
    ) -> AnalysisJob:
        submission = AnalysisService.validate_submission_for_analysis(
            await self._submissions.get(submission_id), context
        )
        key = idempotency_key if idempotency_key is not None else str(uuid4())
        digest = submission_hash(submission)
        config = stable_hash(context.config_payload())
        parameters = (digest, analyzer_id, config)
        async with self._lock:
            previous = await self._repository.get_by_key(key)
            if previous:
                if previous.parameters != parameters:
                    raise IdempotencyConflict
                return previous
            job = AnalysisJob(
                job_id=str(uuid4()),
                submission_id=submission_id,
                submission_hash=digest,
                analyzer_id=analyzer_id,
                config_hash=config,
                status="queued",
                attempt_no=await self._repository.next_run_number(parameters),
                created_at=utc_timestamp(),
                idempotency_key=key,
            )
            await self._executor.enqueue(job, context)
            return job

    async def summary(self) -> JobSummary:
        return await self._repository.summary()

    async def list_reports(self, submission_id: str) -> list[AnalysisReport]:
        return await self._repository.list_reports(submission_id)

    async def get_job(self, job_id: str) -> AnalysisJob:
        job = await self._repository.get(job_id)
        if job is None:
            raise JobNotFoundError(job_id)
        return job

    async def cancel(self, job_id: str) -> AnalysisJob:
        return await self._executor.cancel(job_id)

    async def get_report(self, job_id: str) -> AnalysisReport | None:
        await self.get_job(job_id)
        return await self._repository.get_report(job_id)
