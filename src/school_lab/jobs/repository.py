from typing import ClassVar, Protocol

from school_lab.errors import JobNotFoundError
from school_lab.jobs.models import AnalysisJob, JobStatus
from school_lab.models import AnalysisReport


class JobRepository(Protocol):
    async def add(self, job: AnalysisJob) -> None: ...

    async def get(self, job_id: str) -> AnalysisJob | None: ...

    async def update(self, job: AnalysisJob) -> None: ...

    async def complete(self, job: AnalysisJob, report: AnalysisReport) -> None: ...

    async def get_report(self, job_id: str) -> AnalysisReport | None: ...


class InMemoryJobRepository:
    _transitions: ClassVar[dict[JobStatus, tuple[JobStatus, ...]]] = {
        "queued": ("running", "cancelled"),
        "running": ("succeeded", "failed", "timed_out", "cancelled"),
    }

    def __init__(self) -> None:
        self._jobs: dict[str, AnalysisJob] = {}
        self._reports: dict[str, AnalysisReport] = {}

    async def add(self, job: AnalysisJob) -> None:
        if job.status != "queued" or job.job_id in self._jobs:
            raise ValueError("Новое задание должно иметь уникальный ID и статус queued")
        self._jobs[job.job_id] = job

    async def get(self, job_id: str) -> AnalysisJob | None:
        return self._jobs.get(job_id)

    def _check_transition(self, job: AnalysisJob) -> None:
        previous = self._jobs.get(job.job_id)
        if previous is None:
            raise JobNotFoundError(job.job_id)
        if job.status not in self._transitions.get(previous.status, ()):
            raise ValueError(
                f"Недопустимый переход статусов {previous.status} -> {job.status}"
            )

    async def update(self, job: AnalysisJob) -> None:
        if job.status == "succeeded":
            raise ValueError("Статус succeeded сохраняется вместе с отчётом")
        self._check_transition(job)
        self._jobs[job.job_id] = job

    async def complete(self, job: AnalysisJob, report: AnalysisReport) -> None:
        if job.status != "succeeded":
            raise ValueError("Для сохранения отчёта требуется статус succeeded")
        self._check_transition(job)
        self._reports[job.job_id] = report
        self._jobs[job.job_id] = job

    async def get_report(self, job_id: str) -> AnalysisReport | None:
        return self._reports.get(job_id)
