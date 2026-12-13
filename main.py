import argparse
from pathlib import Path

from school_lab.backend import import_jsonl
from school_lab.errors import SubmissionError
from school_lab.repositories import InMemorySubmissionRepository
from school_lab.services import SubmissionService


def main() -> None:
    parser = argparse.ArgumentParser(description="Импорт учебных сдач из JSONL")
    parser.add_argument(
        "path",
        nargs="?",
        type=Path,
        default=Path(__file__).resolve().parent / "data" / "invalid_submissions.jsonl",
        help="путь к файлу (по умолчанию data/submissions.jsonl)",
    )
    args = parser.parse_args()
    service = SubmissionService(InMemorySubmissionRepository())
    try:
        for row in import_jsonl(args.path, service):
            outcome = row.outcome
            if isinstance(outcome, SubmissionError):
                result = {"line_no": row.line_no, "error": outcome.to_dict()}
            else:
                result = {
                    "line_no": row.line_no,
                    "status": outcome.status,
                    "submission_id": outcome.submission_id,
                    "content_hash": outcome.content_hash,
                }
            print(result)
    except OSError as exc:
        parser.exit(1, f"Ошибка импорта: {exc}\n")


if __name__ == "__main__":
    main()
