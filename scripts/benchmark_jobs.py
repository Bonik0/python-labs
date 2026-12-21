"""Сравнение исполнителей на синтетическом корпусе ЛР2 и имитации I/O."""

import asyncio
import logging
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import replace
from itertools import repeat
from multiprocessing import get_context
from pathlib import Path
from statistics import median
from threading import Lock
from time import perf_counter, sleep

from school_lab.application import Application, build_application, build_job_service
from school_lab.assignments import load_assignments
from school_lab.backend import import_source
from school_lab.jobs.retry import RetryPolicy
from school_lab.models import AnalysisContext, AnalysisReport, Submission
from school_lab.services import AnalysisService
from school_lab.sources import JSONLSource

LOGGER = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]
JOB_COUNT = 20
WORKERS = 3
REPEATS = 3
IO_DELAY = 0.02


Corpus = tuple[Submission, ...]
Timing = tuple[float, int]


def load_corpus() -> tuple[Corpus, AnalysisContext]:
    path = ROOT / "data/lab2/submissions.jsonl"
    app = build_application()
    summary = import_source(JSONLSource(path), app.submission_service)
    if summary.errors:
        raise ValueError(summary.errors)
    assignments = load_assignments(ROOT / "data/assignments.json")
    context = AnalysisContext(assignments["assignment-01"])
    corpus = tuple(app.repository.iter_by_assignment(context.assignment.assignment_id))
    return corpus, context


def build_with_corpus(corpus: Corpus) -> Application:
    app = build_application()
    for submission in corpus:
        app.submission_service.accept(submission)
    return app


def run_job(
    workload: str, corpus: Corpus, submission_id: str, context: AnalysisContext
) -> bool:
    try:
        if workload == "I/O":
            sleep(IO_DELAY)
        else:
            app = build_with_corpus(corpus)
            app.analysis_service.run(submission_id, "token-jaccard", context)
    except Exception:
        LOGGER.exception("Ошибка измерения %s для сдачи %s", workload, submission_id)
        return False
    return True


def measure(
    workload: str,
    mode: str,
    corpus: Corpus,
    ids: Sequence[str],
    context: AnalysisContext,
) -> Timing:
    inputs = (repeat(workload), repeat(corpus), ids, repeat(context))
    start = perf_counter()
    if mode == "sequential":
        completed = sum(map(run_job, *inputs))
    else:
        pool = (
            ThreadPoolExecutor(max_workers=WORKERS)
            if mode == "threads"
            else ProcessPoolExecutor(
                max_workers=WORKERS, mp_context=get_context("spawn")
            )
        )
        with pool:
            completed = sum(pool.map(run_job, *inputs))
    return perf_counter() - start, len(ids) - completed


def print_row(
    workload: str, mode: str, runs: Sequence[Timing], baseline: float
) -> None:
    elapsed = median(seconds for seconds, _ in runs)
    throughput = median((JOB_COUNT - errors) / seconds for seconds, errors in runs)
    errors = sum(errors for _, errors in runs)
    print(
        f"{workload:<14} {mode:<13} {elapsed:>8.3f} {throughput:>9.1f} "
        f"{errors:>8} {baseline / elapsed:>8.2f}  "
        + " ".join(f"{seconds:.3f}" for seconds, _ in runs)
    )


class MeasuredAnalysisService(AnalysisService):
    def __init__(self, service: AnalysisService, delay: float) -> None:
        super().__init__(service.repository, service.registry)
        self.delay = delay
        self.lock = Lock()
        self.active = self.peak = 0

    def run(
        self, submission_id: str, analyzer_name: str, context: AnalysisContext
    ) -> AnalysisReport:
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            if self.delay:
                sleep(self.delay)
            return super().run(submission_id, analyzer_name, context)
        finally:
            with self.lock:
                self.active -= 1


async def run_through_service(
    app: Application, ids: Sequence[str], analyzer_id: str, context: AnalysisContext
) -> int:
    async with build_job_service(
        app, retry=RetryPolicy(), concurrency_limit=WORKERS
    ) as service:
        pending = {
            (
                await service.submit(
                    submission_id, analyzer_id, context, f"benchmark-{index}"
                )
            ).job_id
            for index, submission_id in enumerate(ids)
        }
        errors = 0
        while pending:
            for job_id in tuple(pending):
                job = await service.get_job(job_id)
                if job.status in ("queued", "running"):
                    continue
                pending.remove(job_id)
                errors += (
                    job.status != "succeeded"
                    or await service.get_report(job_id) is None
                )
            if pending:
                await asyncio.sleep(0.001)
        return errors


def measure_in_app(
    workload: str,
    concurrent: bool,
    corpus: Corpus,
    ids: Sequence[str],
    context: AnalysisContext,
) -> tuple[Timing, int]:
    analyzer_id = "length" if workload == "I/O" else "token-jaccard"
    app = build_with_corpus(corpus)
    service = MeasuredAnalysisService(
        app.analysis_service, IO_DELAY if workload == "I/O" else 0
    )
    app = replace(app, analysis_service=service)
    start = perf_counter()
    if concurrent:
        errors = asyncio.run(run_through_service(app, ids, analyzer_id, context))
    else:
        errors = 0
        for submission_id in ids:
            try:
                service.run(submission_id, analyzer_id, context)
            except Exception:
                LOGGER.exception("Ошибка анализа сдачи %s", submission_id)
                errors += 1
    elapsed = perf_counter() - start
    if service.peak > (WORKERS if concurrent else 1):
        raise RuntimeError(f"Превышен лимит конкурентности: {service.peak}")
    return (elapsed, errors), service.peak


def main() -> None:
    corpus, context = load_corpus()
    ids = tuple(item.submission_id for item in corpus[:JOB_COUNT])
    if len(ids) != JOB_COUNT:
        raise ValueError("Недостаточно сдач в синтетическом корпусе")

    print(f"{JOB_COUNT} заданий, {WORKERS} воркера, {REPEATS} повтора, процессы: spawn")
    print(
        "Нагрузка       Режим           Медиана   Заданий/с  Ошибок* Ускорение  Запуски, с"
    )
    print("* Сумма ошибок за все повторы")
    for workload in ("I/O", "token-jaccard"):
        timings = {}
        for mode in ("sequential", "threads", "processes"):
            runs = [
                measure(workload, mode, corpus, ids, context) for _ in range(REPEATS)
            ]
            timings[mode] = runs
            baseline = median(seconds for seconds, _ in timings["sequential"])
            print_row(workload, mode, runs, baseline)

    print("\nПриложение с общим репозиторием: прямой запуск и JobService")
    print(
        "Нагрузка       Режим           Медиана   Заданий/с  Ошибок* Ускорение  Запуски, с"
    )
    for workload in ("I/O", "token-jaccard"):
        baseline = None
        for concurrent in (False, True):
            results = [
                measure_in_app(workload, concurrent, corpus, ids, context)
                for _ in range(REPEATS)
            ]
            runs, peaks = zip(*results, strict=True)
            if baseline is None:
                baseline = median(seconds for seconds, _ in runs)
            print_row(
                workload, "JobService" if concurrent else "sequential", runs, baseline
            )
            print(f"  Пик одновременных анализов: {max(peaks)}")


if __name__ == "__main__":
    main()
