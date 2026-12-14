from collections.abc import Iterator
from typing import Protocol

from school_lab.models import Submission


class SubmissionRepository(Protocol):
    def iter_by_assignment(self, assignment_id: str) -> Iterator[Submission]: ...

    def get(self, submission_id: str) -> Submission | None: ...

    def add_if_absent(self, submission: Submission) -> Submission | None:
        """Сохранить сдачу или вернуть ранее сохранённую."""


class InMemorySubmissionRepository:
    def __init__(self) -> None:
        self._items: dict[str, Submission] = {}

    def get(self, submission_id: str) -> Submission | None:
        return self._items.get(submission_id)

    def add_if_absent(self, submission: Submission) -> Submission | None:
        previous = self._items.get(submission.submission_id)
        if previous is None:
            self._items[submission.submission_id] = submission
        return previous

    def __len__(self) -> int:
        return len(self._items)

    def iter_by_assignment(self, assignment_id: str) -> Iterator[Submission]:
        return (
            item for item in self._items.values() if item.assignment_id == assignment_id
        )
