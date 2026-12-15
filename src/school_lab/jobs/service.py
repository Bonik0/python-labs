from types import TracebackType
from typing import Self
from uuid import uuid4

from school_lab.errors import JobNotFoundError
from school_lab.hashing import stable_hash, submission_hash
from school_lab.jobs.executor import JobExecutor
from school_lab.jobs.models import AnalysisJob, utc_timestamp
from school_lab.jobs.repository import JobRepository
from school_lab.models import AnalysisContext, AnalysisReport
from school_lab.services import AnalysisService


class JobService:
    def __init__(
        self,
        analysis_service: AnalysisService,
        repository: JobRepository,
        executor: JobExecutor,
    ) -> None:
        self._analysis_service = analysis_service
        self._repository = repository
        self._executor = executor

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

    async def submit(
        self, submission_id: str, analyzer_id: str, context: AnalysisContext
    ) -> AnalysisJob:
        submission = self._analysis_service.get_submission_for_analysis(
            submission_id, context
        )

        job = AnalysisJob(
            job_id=str(uuid4()),
            submission_id=submission_id,
            submission_hash=submission_hash(submission),
            analyzer_id=analyzer_id,
            config_hash=stable_hash(context.config_payload()),
            status="queued",
            attempt_no=1,
            created_at=utc_timestamp(),
        )
        await self._executor.enqueue(job, context)
        return job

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
