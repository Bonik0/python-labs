from collections.abc import Iterable, Iterator
from itertools import combinations
from typing import Protocol

from school_lab.models import Submission
from school_lab.repositories import SubmissionRepository


def eligible(left: Submission, right: Submission) -> bool:
    return (
        left.assignment_id == right.assignment_id
        and left.student_id != right.student_id
        and left.submission_id != right.submission_id
    )


class CandidateSearch(Protocol):
    def candidates(self, query: Submission) -> Iterable[Submission]:
        """Вернуть допустимые сдачи для сравнения с query."""

    def pairs(self, assignment_id: str) -> Iterable[tuple[Submission, Submission]]:
        """Вернуть допустимые пары сдач задания без повторов."""


class FullScanCandidates:
    def __init__(self, repository: SubmissionRepository) -> None:
        self.repository = repository

    def candidates(self, query: Submission) -> Iterator[Submission]:
        for other in self.repository.iter_by_assignment(query.assignment_id):
            if eligible(query, other):
                yield other

    def pairs(self, assignment_id: str) -> Iterator[tuple[Submission, Submission]]:
        for left, right in combinations(
            self.repository.iter_by_assignment(assignment_id), 2
        ):
            if eligible(left, right):
                yield left, right
