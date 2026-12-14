"""ЛР2. Сравнение сдач и поиск похожих работ."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from school_lab.application import build_application
from school_lab.assignments import load_assignments
from school_lab.backend import import_source
from school_lab.errors import AnalysisFailure
from school_lab.models import AnalysisContext
from school_lab.similarity.service import SimilarityService
from school_lab.sources import JSONLSource

DATA = Path(__file__).resolve().parents[1] / "data"
ASSIGNMENTS = DATA / "assignments.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Сравнение учебных сдач из JSONL")
    parser.add_argument(
        "path",
        nargs="?",
        type=Path,
        default=DATA / "lab2" / "submissions.jsonl",
        help="путь к файлу (по умолчанию data/lab2/submissions.jsonl)",
    )
    parser.add_argument("--assignment-id", required=True, help="идентификатор задания")
    parser.add_argument("--submission-id", help="сдача для поиска похожих работ")
    parser.add_argument("--top-k", type=int, help="число кандидатов (по умолчанию 3)")
    parser.add_argument("--search", choices=("full", "index"), default="full")
    args = parser.parse_args(argv)
    if args.top_k is not None and (not args.submission_id or args.top_k < 1):
        parser.error("--top-k требует --submission-id и положительного k")

    try:
        assignments = load_assignments(ASSIGNMENTS)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Ошибка справочника заданий: {exc}\n")
    if args.assignment_id not in assignments:
        parser.error("Укажите известное задание через --assignment-id")

    app = build_application(search=args.search)
    try:
        summary = import_source(JSONLSource(args.path), app.submission_service)
    except OSError as exc:
        parser.exit(2, f"Ошибка импорта: {exc}\n")
    print(json.dumps(asdict(summary), ensure_ascii=False), file=sys.stderr)

    context = AnalysisContext(assignments[args.assignment_id])
    try:
        app.similarity_service.prepare_assignment(context)
        print_comparisons(app.similarity_service, context, args)
    except (OSError, AnalysisFailure, ValueError) as exc:
        parser.exit(2, f"Ошибка сравнения: {exc}\n")
    return 1 if summary.errors else 0


def print_comparisons(
    service: SimilarityService, context: AnalysisContext, args: argparse.Namespace
) -> None:
    if args.submission_id is None:
        results = service.compare_assignment(context)
    else:
        results = service.top_k(args.submission_id, context, args.top_k or 3)

    for result in results:
        print(json.dumps(asdict(result), ensure_ascii=False))


if __name__ == "__main__":
    raise SystemExit(main())
