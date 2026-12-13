from pathlib import Path

import pytest

from school_lab.parsing import decode_json
from school_lab.repositories import InMemorySubmissionRepository
from school_lab.services import SubmissionService

DATA = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture
def payload() -> dict[str, object]:
    with (DATA / "submissions.jsonl").open(encoding="utf-8") as file:
        raw = decode_json(next(file))
    assert isinstance(raw, dict)
    return raw


@pytest.fixture
def service() -> SubmissionService:
    return SubmissionService(InMemorySubmissionRepository())
