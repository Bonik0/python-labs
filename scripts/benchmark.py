"""Последовательные измерения подготовки и поиска на синтетических данных."""

import gc
import json
import platform
import random
import sys
import tracemalloc
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from school_lab.application import build_application
from school_lab.backend import import_source
from school_lab.models import AnalysisContext, Assignment
from school_lab.similarity.service import SimilarityService
from school_lab.sources import JSONLSource

ROOT = Path(__file__).resolve().parents[1]
SEED = 42
REPEATS = 3
QUERIES = 30
K = 5
LINES = (4, 6, 8, 10)
CTX = AnalysisContext(Assignment("assignment-01", "from typing import Iterable\n", ()))


Pairs = set[tuple[str, str]]
Measurements = dict[str, float]


def generate(path: Path, size: int) -> list[str]:
    with (ROOT / "data/lab2/submissions.jsonl").open() as source:
        base = json.loads(next(source))
    with path.open("w", encoding="utf8") as out:
        for i in range(size):
            group = i // 10
            length = LINES[group % len(LINES)]
            suffix = group if i % 10 < 5 else size + i
            lines = [f"x{group}_{j} = {group + j}" for j in range(length // 2)]
            lines.extend(f"y{suffix}_{j} = {suffix + j}" for j in range(length // 2))
            code = CTX.assignment.allowed_template + "\n".join(lines) + "\n"
            print(
                json.dumps(
                    dict(base, submission_id=f"s{i}", student_id=f"u{i}", code=code)
                ),
                file=out,
            )
    return [f"s{i}" for i in random.Random(SEED).sample(range(size), QUERIES)]


def prepare(path: Path, method: str) -> SimilarityService:
    app = build_application(method)
    summary = import_source(JSONLSource(path), app.submission_service)
    if summary.errors:
        raise ValueError(summary.errors)
    app.similarity_service.prepare_assignment(CTX)
    return app.similarity_service


def run_once(path: Path, method: str, queries: list[str]) -> tuple[Measurements, Pairs]:
    gc.collect()
    start = perf_counter()
    service = prepare(path, method)
    prepared = perf_counter()
    hits = [service.top_k(q, CTX, K) for q in queries]
    end = perf_counter()

    comparisons = sum(
        1 for q in queries for _ in service.search.candidates(service.repository.get(q))
    )
    pairs = {
        (p.left_submission_id, p.right_submission_id) for batch in hits for p in batch
    }
    del service

    gc.collect()
    tracemalloc.start()
    try:
        traced = prepare(path, method)
        prepare_peak = tracemalloc.get_traced_memory()[1]
        traced_hits = [traced.top_k(q, CTX, K) for q in queries]
        total_peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    if traced_hits != hits:
        raise RuntimeError("Результаты поиска при измерении памяти изменились")

    return {
        "prepare_ms": (prepared - start) * 1000,
        "top5_ms": (end - prepared) * 1000,
        "prepare_peak_mib": prepare_peak / 2**20,
        "total_peak_mib": total_peak / 2**20,
        "comparisons": comparisons,
    }, pairs


def measure(path: Path, method: str, queries: list[str]) -> tuple[dict, Pairs]:
    runs = []
    for _ in range(REPEATS):
        timing, pairs = run_once(path, method, queries)
        runs.append(timing)
    med = {key: median(run[key] for run in runs) for key in runs[0]}
    return {"runs": runs, "median": med}, pairs


def main() -> None:
    output = {
        "python": sys.version,
        "os": platform.platform(),
        "cpu": platform.processor(),
        "seed": SEED,
        "repeats": REPEATS,
        "k": K,
        "lines": LINES,
        "group_size": 10,
        "copies_per_group": 5,
        "sizes": {},
    }
    with TemporaryDirectory() as folder:
        path = Path(folder) / "load.jsonl"
        for size in (100, 1000, 5000):
            queries = generate(path, size)
            full, reference = measure(path, "full", queries)
            index, found = measure(path, "index", queries)
            result = {
                "queries": queries,
                "full": full,
                "index": index,
                "speedup": full["median"]["top5_ms"] / index["median"]["top5_ms"],
                "recall_at_5": len(reference & found) / len(reference),
            }
            output["sizes"][size] = result
            print(
                size, full["median"], index["median"], result["recall_at_5"], flush=True
            )

    target = ROOT / "reports/lab-2/benchmark.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(output, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
