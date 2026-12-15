import asyncio
import logging
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import TracebackType
from typing import Literal, Self

from school_lab.errors import ExecutorClosedError, JobNotFoundError, QueueFullError
from school_lab.jobs.models import AnalysisJob, utc_timestamp
from school_lab.jobs.repository import JobRepository
from school_lab.models import AnalysisContext, AnalysisReport
from school_lab.services import AnalysisService

LOGGER = logging.getLogger(__name__)


class JobExecutor:
    def __init__(
        self,
        repository: JobRepository,
        analysis_service: AnalysisService,
        *,
        concurrency_limit: int = 3,
        queue_limit: int = 20,
        timeout_seconds: float = 30.0,
    ) -> None:
        if concurrency_limit <= 0 or queue_limit <= 0 or timeout_seconds <= 0:
            raise ValueError("Лимиты и тайм-аут должны быть больше нуля")
        self._repository = repository
        self._analysis_service = analysis_service
        self._concurrency_limit = concurrency_limit
        self._queue_limit = queue_limit
        self._timeout_seconds = timeout_seconds
        self._queue: OrderedDict[str, tuple[AnalysisJob, AnalysisContext]] = (
            OrderedDict()
        )
        self._running: dict[str, AnalysisJob] = {}
        self._lock = asyncio.Lock()
        self._wake_up = asyncio.Event()
        self._pool: ThreadPoolExecutor | None = None
        self._workers: list[asyncio.Task[None]] = []
        self._accepting = False

    async def _add_queued_job(self, job: AnalysisJob, context: AnalysisContext) -> None:
        await self._repository.add(job)
        self._queue[job.job_id] = (job, context)

    async def _mark_running(self, job: AnalysisJob) -> AnalysisJob:
        running = replace(job, status="running", started_at=utc_timestamp())
        await self._repository.update(running)
        self._running[job.job_id] = running
        return running

    async def _finish_successfully(
        self, job: AnalysisJob, report: AnalysisReport
    ) -> None:
        succeeded = replace(job, status="succeeded", finished_at=utc_timestamp())
        await self._repository.complete(succeeded, report)
        self._running.pop(job.job_id)

    async def _finish_with_error(
        self,
        job: AnalysisJob,
        status: Literal["failed", "timed_out", "cancelled"],
        error_code: str,
    ) -> AnalysisJob:
        finished = replace(
            job, status=status, finished_at=utc_timestamp(), error_code=error_code
        )
        await self._repository.update(finished)
        self._queue.pop(job.job_id, None)
        self._running.pop(job.job_id, None)
        return finished

    async def _save_outcome(
        self,
        job: AnalysisJob,
        analysis: asyncio.Future[AnalysisReport],
        *,
        timed_out: bool,
    ) -> None:
        if timed_out:
            await self._finish_with_error(job, "timed_out", "timeout")
            return

        if analysis.cancelled() or analysis.exception() is not None:
            await self._finish_with_error(job, "failed", "analysis_failed")
            return

        await self._finish_successfully(job, analysis.result())

    async def _take_next(self) -> tuple[AnalysisJob, AnalysisContext] | None:
        while True:
            async with self._lock:
                if not self._accepting:
                    return None

                if self._queue:
                    _, (job, context) = self._queue.popitem(last=False)
                    job = await self._mark_running(job)
                    return job, context

                self._wake_up.clear()

            await self._wake_up.wait()

    async def _execute(self, job: AnalysisJob, context: AnalysisContext) -> None:
        analysis = asyncio.get_running_loop().run_in_executor(
            self._pool,
            self._analysis_service.run,
            job.submission_id,
            job.analyzer_id,
            context,
        )
        done, _ = await asyncio.wait([analysis], timeout=self._timeout_seconds)
        async with self._lock:
            if job.job_id in self._running:
                await self._save_outcome(job, analysis, timed_out=not done)

        await asyncio.gather(analysis, return_exceptions=True)

    async def _worker(self) -> None:
        while True:
            job_id = None
            try:
                item = await self._take_next()
                if item is None:
                    return
                job, context = item
                job_id = job.job_id
                await self._execute(job, context)
            except Exception as exc:
                LOGGER.error(
                    "Воркер остановлен из-за ошибки %s, job_id=%s",
                    type(exc).__name__,
                    job_id,
                )
                raise

    async def __aenter__(self) -> Self:
        if self._pool is not None:
            raise RuntimeError("Исполнитель уже запущен")
        self._pool = ThreadPoolExecutor(max_workers=self._concurrency_limit)
        self._lock = asyncio.Lock()
        self._wake_up = asyncio.Event()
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
            await self._add_queued_job(job, context)
            self._wake_up.set()

    async def cancel(self, job_id: str) -> AnalysisJob:
        async with self._lock:
            job = await self._repository.get(job_id)
            if job is None:
                raise JobNotFoundError(job_id)
            if job.status not in ("queued", "running"):
                return job

            return await self._finish_with_error(job, "cancelled", "cancelled")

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

    async def _cancel_pending(self) -> None:
        async with self._lock:
            self._wake_up.set()
            pending = [job for job, _ in self._queue.values()]
            pending.extend(self._running.values())
            self._queue.clear()
            self._running.clear()
            for job in pending:
                await self._finish_with_error(job, "cancelled", "cancelled")

    async def _shutdown(self) -> None:
        try:
            await self._cancel_pending()
        finally:
            await self._close_workers()

    async def _close_workers(self) -> None:
        try:
            await asyncio.gather(*self._workers, return_exceptions=True)
        finally:
            if self._pool is not None:
                await asyncio.to_thread(self._pool.shutdown)
                self._pool = None
            self._workers.clear()
