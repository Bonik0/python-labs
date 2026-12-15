"""ЛР1. Анализ принятых сдач."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from school_lab.application import build_application
from school_lab.assignments import load_assignments
from school_lab.backend import import_source
from school_lab.models import AnalysisContext
from school_lab.sources import JSONLSource

DATA = Path(__file__).resolve().parents[1] / "data"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Импорт и анализ учебных сдач из JSONL"
    )
    parser.add_argument(
        "path",
        nargs="?",
        type=Path,
        default=DATA / "submissions.jsonl",
        help="путь к файлу (по умолчанию data/submissions.jsonl)",
    )
    args = parser.parse_args(argv)
    try:
        assignments = load_assignments(DATA / "assignments.json")
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Ошибка справочника заданий: {exc}\n")

    app = build_application()
    try:
        summary = import_source(JSONLSource(args.path), app.submission_service)
    except OSError as exc:
        parser.exit(2, f"Ошибка импорта: {exc}\n")

    print(json.dumps(asdict(summary), ensure_ascii=False, indent=2))
    exit_code = 1 if summary.errors else 0
    reports = []
    for submission_id in summary.accepted:
        submission = app.repository.get(submission_id)
        assignment = assignments.get(submission.assignment_id)
        if assignment is None:
            print(
                f"Пропущен анализ {submission_id!r}. "
                f"Неизвестное задание {submission.assignment_id!r}.",
                file=sys.stderr,
            )
            exit_code = 1
            continue
        context = AnalysisContext(assignment)
        for analyzer in ("length", "template", "token-jaccard"):
            report = app.analysis_service.run(submission_id, analyzer, context)
            reports.append(asdict(report))
    print(json.dumps(reports, ensure_ascii=False, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
