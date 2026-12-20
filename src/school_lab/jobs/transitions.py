from dataclasses import replace

from school_lab.errors import InvalidJobTransition
from school_lab.jobs.models import AnalysisJob, JobAttempt
from school_lab.models import AnalysisReport


def check_new_job(job: AnalysisJob) -> None:
    if job.status != "queued" or job.started_at or job.finished_at or job.error_code:
        raise InvalidJobTransition("Новое задание должно ожидать первого запуска")


def check_report(job: AnalysisJob, report: AnalysisReport) -> None:
    if not isinstance(report, AnalysisReport):
        raise TypeError("Для успешного завершения требуется AnalysisReport")
    if (
        report.submission_id != job.submission_id
        or report.submission_hash != job.submission_hash
        or report.analyzer_id != job.analyzer_id
        or report.config_hash != job.config_hash
    ):
        raise ValueError("Отчёт не соответствует параметрам задания")


def _check_queued(job: AnalysisJob, last: JobAttempt | None) -> None:
    if job.status != "queued":
        raise InvalidJobTransition("Задание должно быть в очереди")
    if last and last.status == "running":
        raise InvalidJobTransition("У задания в очереди нет активной попытки")


def _active_attempt(job: AnalysisJob, last: JobAttempt | None) -> JobAttempt:
    if job.status != "running" or last is None or last.status != "running":
        raise InvalidJobTransition("Нет активной попытки")
    if last.job_id != job.job_id or last.finished_at is not None:
        raise InvalidJobTransition("Попытка не соответствует заданию")
    return last


def _check_number(attempt: JobAttempt, attempt_no: int | None) -> None:
    if attempt.attempt_no != attempt_no:
        raise InvalidJobTransition("Номер попытки не совпадает с активной")


def start_attempt(
    job: AnalysisJob, last: JobAttempt | None, now: str
) -> tuple[AnalysisJob, JobAttempt]:
    _check_queued(job, last)
    number = last.attempt_no + 1 if last else 1
    attempt = JobAttempt(job.job_id, number, "running", now)
    running = replace(job, status="running", started_at=now, error_code=None)
    return running, attempt


def requeue(
    job: AnalysisJob,
    last: JobAttempt | None,
    now: str,
    *,
    attempt_no: int,
    error_code: str,
) -> tuple[AnalysisJob, JobAttempt]:
    attempt = _active_attempt(job, last)
    _check_number(attempt, attempt_no)
    queued = replace(job, status="queued", finished_at=None, error_code=error_code)
    failed = replace(attempt, status="failed", finished_at=now, error_code=error_code)
    return queued, failed


def complete(
    job: AnalysisJob, last: JobAttempt | None, now: str, *, attempt_no: int
) -> tuple[AnalysisJob, JobAttempt]:
    attempt = _active_attempt(job, last)
    _check_number(attempt, attempt_no)
    finished = replace(job, status="succeeded", finished_at=now, error_code=None)
    closed = replace(attempt, status="succeeded", finished_at=now, error_code=None)
    return finished, closed


def cancel(
    job: AnalysisJob, last: JobAttempt | None, now: str
) -> tuple[AnalysisJob, JobAttempt | None]:
    cancelled = replace(
        job, status="cancelled", finished_at=now, error_code="cancelled"
    )
    if job.status == "queued":
        _check_queued(job, last)
        return cancelled, None

    attempt = _active_attempt(job, last)
    closed = replace(
        attempt, status="cancelled", finished_at=now, error_code="cancelled"
    )
    return cancelled, closed


def fail(
    job: AnalysisJob,
    last: JobAttempt | None,
    now: str,
    *,
    error_code: str,
    attempt_no: int | None = None,
    timed_out: bool = False,
) -> tuple[AnalysisJob, JobAttempt | None]:
    if job.status == "queued":
        _check_queued(job, last)
        if timed_out or attempt_no is not None:
            raise InvalidJobTransition(
                "Для завершения попытки требуется запущенное задание"
            )
        return replace(
            job, status="failed", finished_at=now, error_code=error_code
        ), None

    attempt = _active_attempt(job, last)
    _check_number(attempt, attempt_no)
    status = "timed_out" if timed_out else "failed"
    failed = replace(job, status=status, finished_at=now, error_code=error_code)
    closed = replace(attempt, status=status, finished_at=now, error_code=error_code)
    return failed, closed
