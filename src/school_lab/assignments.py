from pathlib import Path

from pydantic import TypeAdapter

from school_lab.models import Assignment


def load_assignments(path: Path) -> dict[str, Assignment]:
    records = TypeAdapter(list[Assignment]).validate_json(
        path.read_bytes(), strict=True
    )
    assignments = {}
    for assignment in records:
        key = assignment.assignment_id
        if not key.strip():
            raise ValueError("Пустой идентификатор задания")
        if key in assignments:
            raise ValueError(f"Повтор идентификатора задания {key!r}")
        assignments[key] = assignment
    return assignments
