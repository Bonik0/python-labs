import argparse
import json
from dataclasses import asdict
from pathlib import Path

from pydantic import TypeAdapter

from school_lab.application import build_application
from school_lab.backend import import_source
from school_lab.models import AnalysisContext, Assignment
from school_lab.sources import JSONLSource

DATA = Path(__file__).resolve().parent / "data"


def load_assignments(path: Path) -> dict[str, Assignment]:
    records = TypeAdapter(list[Assignment]).validate_json(
        path.read_bytes(), strict=True
    )
    return {assignment.assignment_id: assignment for assignment in records}


def main() -> None:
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
    args = parser.parse_args()

    app = build_application()
    source = JSONLSource(args.path)
    try:
        summary = import_source(source, app.submission_service)
    except OSError as exc:
        parser.exit(1, f"Ошибка импорта: {exc}\n")

    print(json.dumps(asdict(summary), ensure_ascii=False, indent=2))

    assignments = load_assignments(DATA / "assignments.json")
    reports = []
    for submission_id in summary.accepted:
        submission = app.repository.get(submission_id)
        assignment = assignments.get(submission.assignment_id)
        context = AnalysisContext(assignment)
        for analyzer in ("length", "template"):
            report = app.analysis_service.run(submission_id, analyzer, context)
            reports.append(report)
    print(
        json.dumps([asdict(report) for report in reports], ensure_ascii=False, indent=2)
    )


if __name__ == "__main__":
    main()
