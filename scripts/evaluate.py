"""Настройка строго на validation и независимая оценка на test."""

import json
import platform
import sys
from collections.abc import Iterator
from dataclasses import asdict, replace
from pathlib import Path

from school_lab.application import build_application
from school_lab.assignments import load_assignments
from school_lab.backend import import_source
from school_lab.hashing import stable_hash, submission_hash
from school_lab.models import AnalysisContext
from school_lab.similarity.evaluation import (
    candidate_metrics,
    choose_threshold,
    classify,
    metrics,
)
from school_lab.similarity.models import PairReport
from school_lab.similarity.service import SimilarityService
from school_lab.sources import InMemorySource

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/lab2"
OUT = ROOT / "reports/lab-2"
CTX = AnalysisContext(
    load_assignments(DATA.parent / "assignments.json")["assignment-01"]
)


Pair = tuple[str, str]
Labels = dict[Pair, dict]


def read(name: str) -> Iterator[dict]:
    with (DATA / name).open(encoding="utf8") as file:
        for line in file:
            yield json.loads(line)


def load(split: dict) -> tuple[dict[str, list[dict]], dict[str, Labels]]:
    """Проверки происхождения и состава корпуса находятся в tests/test_corpus.py."""
    groups = {}
    for part in ("validation", "test", "functional_only"):
        for family in split[part]:
            if family in groups:
                raise ValueError(f"Семейство встречается дважды: {family}")
            groups[family] = part

    parts = {
        r["submission_id"]: groups[r["family_id"]] for r in read("provenance.jsonl")
    }
    docs = {"validation": [], "test": []}
    for row in read("submissions.jsonl"):
        part = parts[row["submission_id"]]
        if part in docs:
            docs[part].append(row)

    labels = {"validation": {}, "test": {}}
    for row in read("pairs.jsonl"):
        a, b = sorted((row["left_submission_id"], row["right_submission_id"]))
        part = parts[a]
        if part not in labels or part != parts[b] or (a, b) in labels[part]:
            raise ValueError(f"Проверьте разбиение и уникальность пары {a}, {b}")
        labels[part][a, b] = row
    return docs, labels


def prepare(
    rows: list[dict], method: str, threshold: float | None
) -> SimilarityService:
    app = build_application(method, threshold)
    summary = import_source(InMemorySource(rows), app.submission_service)
    if summary.errors or summary.duplicate:
        raise ValueError(summary)
    service = app.similarity_service
    service.prepare_assignment(CTX)
    return service


def scan(service: SimilarityService) -> dict[Pair, PairReport]:
    return {
        tuple(sorted((p.left_submission_id, p.right_submission_id))): p
        for p in service.compare_assignment(CTX)
    }


def index_metadata(service: SimilarityService, context: AnalysisContext) -> dict:
    assignment_id = context.assignment.assignment_id
    items = service.repository.iter_by_assignment(assignment_id)
    postings = service.search.postings
    metadata = {
        "implementation": "1.1",
        "assignment_id": assignment_id,
        "config_hash": service.cache.config_hash(context, service.analyzer.config),
        "corpus_hash": stable_hash(sorted(map(submission_hash, items))),
        "indexed": len(set().union(*postings.values())),
        "unique_features": len(postings),
        "links": sum(map(len, postings.values())),
    }
    return {**metadata, "version": stable_hash(metadata)}


def evaluate(
    rows: list[dict],
    labels: Labels,
    name: str,
    threshold: float,
    predictions: list[dict],
) -> dict:
    full = prepare(rows, "full", threshold)
    baseline = scan(full)
    relevant = {k for k, p in baseline.items() if p.review_required}
    index = prepare(rows, "index", threshold)
    results = {
        "index_metadata": index_metadata(index, CTX),
        "analyzer": asdict(full.analyzer.config),
    }
    for method, reports in (("full", baseline), ("index", scan(index))):
        retrieval = candidate_metrics(relevant, reports.keys(), len(baseline))
        scores = []
        errors = []
        for key, row in labels.items():
            p = reports.get(key)
            if p is None:
                p = baseline[key]
                if p.result.score not in (0, None):
                    raise ValueError(f"Пропущено совпадение {key}")
            scores.append((row["derivation_relation"], p.result.score))
            category = classify(row["derivation_relation"], p.review_required)
            if category in ("FP", "FN", "abstain"):
                errors.append(key)
            predictions.append(
                dict(
                    **row,
                    split=name,
                    search=method,
                    classification=category,
                    review_required=p.review_required,
                    threshold=threshold,
                    config_hash=p.config_hash,
                    **asdict(p.result),
                )
            )
        results[method] = {
            "metrics": metrics(scores, threshold),
            "retrieval": retrieval,
            "errors": errors,
        }
    return results


def diagnostics(base: dict, threshold: float) -> dict:
    """Примеры для защиты вне наборов настройки и оценки."""
    template = (
        "from typing import Iterable\n"
        "def solve(values: Iterable[int]) -> int:\n"
        "    numbers = list(values)\n"
        "    if not numbers:\n"
        "        return 0\n"
    )
    examples = {
        "template-a": template + "    return sum(numbers)\n",
        "template-b": template + "    return max(numbers)\n",
        "loop-a": "def solve(xs):\n    total = 0\n    for x in xs:\n        total += x*x\n    return total\n",
        "loop-b": "def solve(xs):\n    total = 0\n    for x in xs:\n        total += x**2\n    return total\n",
    }
    service = prepare(
        [
            dict(base, submission_id=s, student_id=s, code=code)
            for s, code in examples.items()
        ],
        "index",
        threshold,
    )
    cases = []
    for prefix, allowed in (("template", ""), ("template", template), ("loop", "")):
        context = AnalysisContext(replace(CTX.assignment, allowed_template=allowed))
        service.prepare_assignment(context)
        report = service.compare(prefix + "-a", prefix + "-b", context)
        cases.append(
            {
                "allowed_template": allowed,
                "index": index_metadata(service, context),
                "derivation_relation": False,
                "report": asdict(report),
            }
        )
    return {"sources": examples, "cases": cases}


def main() -> None:
    split = json.loads((DATA / "split.json").read_text(encoding="utf8"))
    docs, labels = load(split)
    run = {
        "version": "1.1",
        "python": sys.version,
        "os": platform.platform(),
        "assignment": asdict(CTX.assignment),
        "split": split,
    }
    validation = prepare(docs["validation"], "full", None)
    threshold = choose_threshold(
        (row["derivation_relation"], validation.compare(a, b, CTX).result.score)
        for (a, b), row in labels["validation"].items()
    )
    run["threshold"] = threshold
    predictions = []
    for name in ("validation", "test"):
        run[name] = evaluate(docs[name], labels[name], name, threshold, predictions)
    run["diagnostics"] = diagnostics(docs["validation"][0], threshold)
    print("Порог", threshold)
    for method in ("full", "index"):
        print("test", method, run["test"][method])
    OUT.mkdir(exist_ok=True, parents=True)
    (OUT / "experiment.json").write_text(
        json.dumps(run, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    with (OUT / "predictions.jsonl").open("w", encoding="utf8") as out:
        for row in predictions:
            print(json.dumps(row, ensure_ascii=False), file=out)


if __name__ == "__main__":
    main()
