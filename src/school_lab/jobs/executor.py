import asyncio
from collections import OrderedDict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from types import TracebackType
from typing import Literal, Self

from school_lab.errors import (
    ExecutorClosedError,
    InvalidJobTransition,
    JobNotFoundError,
    QueueFullError,
)
from school_lab.jobs.logger import JobLogger
from school_lab.jobs.models import AnalysisJob
from school_lab.jobs.repository import JobRepository
from school_lab.jobs.retry import RetryPolicy
from school_lab.jobs.utils import transient
from school_lab.models import AnalysisContext, AnalysisReport
from school_lab.services import AnalysisService


class JobExecutor:
    def __init__(
        self,
        repository: JobRepository,
        analysis_service: AnalysisService,
        *,
        logger: JobLogger,
        retry: RetryPolicy,
        concurrency_limit: int = 3,
        queue_limit: int = 20,
        timeout_seconds: float = 30.0,
    ) -> None:
        if concurrency_limit <= 0 or queue_limit <= 0 or timeout_seconds <= 0:
            raise ValueError("Лимиты и тайм-аут должны быть больше нуля")
        self._repository = repository
        self._logger = logger
        self._retry = retry
        self._space = asyncio.Event()
        self._scheduled: dict[str, int] = {}
        self._analysis_service = analysis_service
        self._concurrency_limit = concurrency_limit
        self._queue_limit = queue_limit
        self._timeout_seconds = timeout_seconds
        self._queue: OrderedDict[str, tuple[AnalysisJob, AnalysisContext]] = (
            OrderedDict()
        )
        self._lock = asyncio.Lock()
        self._wake_up = asyncio.Event()
        self._pool: ThreadPoolExecutor | None = None
        self._workers: list[asyncio.Task[None]] = []
        self._accepting = False

    @property
    def ready(self) -> bool:
        return self._accepting and all(not worker.done() for worker in self._workers)

    def _mark_queued(
        self,
        job: AnalysisJob,
        context: AnalysisContext,
        number: int,
        event: Literal["queued", "recovered"],
    ) -> None:
        self._scheduled[job.job_id] = number
        self._queue[job.job_id] = (job, context)
        self._logger.log(job, event, number)
        self._wake_up.set()

    def _finish(self, job: AnalysisJob, *, cause: str | None = None) -> None:
        self._queue.pop(job.job_id, None)
        number = self._scheduled.pop(job.job_id, 0)
        self._logger.log(job, "finished", number, cause=cause)

    async def _mark_running(self, job: AnalysisJob) -> AnalysisJob:
        running, attempt = await self._repository.start_attempt(job.job_id)
        self._scheduled[job.job_id] = attempt.attempt_no
        self._logger.log(running, "started", attempt.attempt_no)
        return running

    async def _mark_requeued(
        self, job: AnalysisJob, number: int, error: BaseException
    ) -> AnalysisJob:
        queued = await self._repository.requeue(
            job.job_id, number, "dependency_unavailable"
        )
        self._logger.log(queued, "retry", number, cause=type(error).__name__)
        return queued

    async def _mark_succeeded(
        self, job: AnalysisJob, number: int, report: AnalysisReport
    ) -> None:
        succeeded, saved = await self._repository.complete(job.job_id, number, report)
        self._logger.log(
            succeeded, "completed", number, analyzer_version=saved.analyzer_version
        )

    async def _mark_failed(
        self, job: AnalysisJob, number: int, error_code: str, error: BaseException
    ) -> None:
        failed = await self._repository.fail(job.job_id, error_code, attempt_no=number)
        self._finish(failed, cause=type(error).__name__)

    async def _mark_timed_out(self, job: AnalysisJob, number: int) -> None:
        timed_out = await self._repository.fail(
            job.job_id, "timeout", attempt_no=number, timed_out=True
        )
        self._finish(timed_out)

    async def _mark_cancelled(self, job: AnalysisJob) -> AnalysisJob:
        cancelled = await self._repository.cancel(job.job_id)
        self._finish(cancelled)
        return cancelled

    async def _save_if_scheduled(
        self, job: AnalysisJob, number: int, report: AnalysisReport
    ) -> None:
        async with self._lock:
            if job.job_id not in self._scheduled:
                return
            await self._mark_succeeded(job, number, report)

    async def _save_report(
        self, job: AnalysisJob, number: int, report: AnalysisReport
    ) -> None:
        for n in range(1, self._retry.max_attempts + 1):
            try:
                await self._save_if_scheduled(job, number, report)
                return
            except Exception as exc:
                if not transient(exc) or n == self._retry.max_attempts:
                    raise
                self._logger.log(
                    job,
                    "retry_save",
                    number,
                    error_code="storage_unavailable",
                    analyzer_version=report.analyzer_version,
                )
                await self._retry.pause(n)

    async def _take_next(self) -> tuple[AnalysisJob, AnalysisContext] | None:
        while True:
            async with self._lock:
                if not self._accepting:
                    return None

                if self._queue:
                    _, (job, context) = self._queue.popitem(last=False)
                    self._space.set()
                    return job, context

                self._wake_up.clear()

            await self._wake_up.wait()

    async def _run_attempt(
        self, job: AnalysisJob, number: int, context: AnalysisContext
    ) -> AnalysisJob | None:
        analysis = asyncio.get_running_loop().run_in_executor(
            self._pool,
            self._analysis_service.run,
            job.submission_id,
            job.analyzer_id,
            context,
        )
        try:
            done, _ = await asyncio.wait([analysis], timeout=self._timeout_seconds)
            async with self._lock:
                if job.job_id not in self._scheduled:
                    return None
                if not done:
                    await self._mark_timed_out(job, number)
                    return None

                error = analysis.exception()
                if error is not None:
                    if not transient(error):
                        await self._mark_failed(job, number, "analysis_failed", error)
                        return None
                    if number >= self._retry.max_attempts:
                        await self._mark_failed(job, number, "retry_exhausted", error)
                        return None
                    return await self._mark_requeued(job, number, error)

            await self._save_report(job, number, analysis.result())
            return None
        finally:
            await asyncio.gather(analysis, return_exceptions=True)

    async def _execute(self, job: AnalysisJob, context: AnalysisContext) -> None:
        number = self._scheduled.get(job.job_id, 0)
        try:
            while True:
                async with self._lock:
                    if not self._accepting or job.job_id not in self._scheduled:
                        return
                    job = await self._mark_running(job)
                    number = self._scheduled[job.job_id]

                queued = await self._run_attempt(job, number, context)
                if queued is None:
                    return
                job = queued
                await self._retry.pause(number)
        except Exception as exc:
            self._logger.log(job, "worker_error", number, error_code=type(exc).__name__)
        finally:
            self._scheduled.pop(job.job_id, None)

    async def _worker(self) -> None:
        while True:
            item = await self._take_next()
            if item is None:
                return
            job, context = item
            await self._execute(job, context)

    async def _wait_for_shutdown(self) -> None:
        shutdown = asyncio.create_task(self._shutdown())
        cancellation = None
        while not shutdown.done():
            try:
                await asyncio.wait([shutdown])
            except asyncio.CancelledError as exc:
                cancellation = exc
        shutdown.result()
        if cancellation is not None:
            raise cancellation

    async def _shutdown(self) -> None:
        async with self._lock:
            self._wake_up.set()
            self._queue.clear()
            self._scheduled.clear()
        await asyncio.gather(*self._workers, return_exceptions=True)
        if self._pool is not None:
            await asyncio.to_thread(self._pool.shutdown)
            self._pool = None
        self._workers.clear()

    async def _last_attempt_number(self, job: AnalysisJob) -> int:
        history = await self._repository.attempts(job.job_id)
        if not history and job.status == "running":
            raise InvalidJobTransition("Нет попытки для восстановления")
        return history[-1].attempt_no if history else 0

    async def _fail_recovery(
        self, job: AnalysisJob, number: int, error_code: str
    ) -> None:
        failed = await self._repository.fail(
            job.job_id,
            error_code,
            attempt_no=number if job.status == "running" else None,
        )
        self._logger.log(failed, "recovery_failed", number, error_code=error_code)

    async def _restore(
        self, job: AnalysisJob, context: AnalysisContext, count: int
    ) -> None:
        while True:
            async with self._lock:
                if len(self._queue) < self._queue_limit:
                    self._mark_queued(job, context, count, "recovered")
                    return
                self._space.clear()
            await self._space.wait()

    async def __aenter__(self) -> Self:
        if self._pool is not None:
            raise RuntimeError("Исполнитель уже запущен")
        self._pool = ThreadPoolExecutor(max_workers=self._concurrency_limit)
        self._lock = asyncio.Lock()
        self._wake_up = asyncio.Event()
        self._space = asyncio.Event()
        self._accepting = True
        self._workers = [
            asyncio.create_task(self._worker()) for _ in range(self._concurrency_limit)
        ]
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._accepting = False
        await self._wait_for_shutdown()

    async def enqueue(self, job: AnalysisJob, context: AnalysisContext) -> None:
        async with self._lock:
            if not self._accepting:
                raise ExecutorClosedError("Исполнитель не принимает задания")
            if len(self._queue) >= self._queue_limit:
                raise QueueFullError("Очередь заданий заполнена")
            await self._repository.add(job)
            self._mark_queued(job, context, 0, "queued")

    async def cancel(self, job_id: str) -> AnalysisJob:
        async with self._lock:
            job = await self._repository.get(job_id)
            if job is None:
                raise JobNotFoundError(job_id)
            if job.status not in ("queued", "running"):
                return job

            return await self._mark_cancelled(job)

    async def recover(
        self, pending: Iterable[tuple[AnalysisJob, AnalysisContext | None]]
    ) -> None:
        if not self.ready:
            raise ExecutorClosedError("Для восстановления нужен запущенный исполнитель")

        prepared = []
        for job, context in pending:
            number = await self._last_attempt_number(job)
            if context is None:
                await self._fail_recovery(job, number, "context_mismatch")
                continue
            if number >= self._retry.max_attempts:
                await self._fail_recovery(job, number, "retry_exhausted")
                continue
            if job.status == "running":
                job = await self._repository.requeue(job.job_id, number, "interrupted")
            prepared.append((job, context, number))

        for job, context, number in prepared:
            await self._restore(job, context, number)
