from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from itertools import combinations
from typing import Protocol

from school_lab.models import Submission
from school_lab.repositories import SubmissionRepository
from school_lab.similarity.models import Feature, SubmissionFeatures


def eligible(left: Submission, right: Submission) -> bool:
    return (
        left.assignment_id == right.assignment_id
        and left.student_id != right.student_id
        and left.submission_id != right.submission_id
    )


class CandidateSearch(Protocol):
    def prepare(self, rows: Iterable[SubmissionFeatures]) -> None:
        """Обработать поток признаков сдач одного задания."""

    def candidates(self, query: Submission) -> Iterable[Submission]:
        """Вернуть кандидатов для сравнения с заданной сдачей."""

    def pairs(self, assignment_id: str) -> Iterable[tuple[Submission, Submission]]:
        """Вернуть допустимые пары сдач задания без повторов."""


class FullScanCandidates:
    def __init__(self, repository: SubmissionRepository) -> None:
        self.repository = repository

    def prepare(self, rows: Iterable[SubmissionFeatures]) -> None:
        for _ in rows:
            pass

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


class InvertedIndexCandidates:
    def __init__(self, repository: SubmissionRepository) -> None:
        self.repository = repository
        self.postings: dict[Feature, set[str]] = defaultdict(set)
        self._features: dict[str, SubmissionFeatures] = {}

    def prepare(self, rows: Iterable[SubmissionFeatures]) -> None:
        self.postings.clear()
        self._features.clear()
        for row in rows:
            self._features[row.submission_id] = row
            if row.error:
                continue
            for feature in row.features:
                self.postings[feature].add(row.submission_id)

    def candidates(self, query: Submission) -> Iterator[Submission]:
        row = self._features.get(query.submission_id)

        if row is None or self.repository.get(query.submission_id) != query:
            raise RuntimeError("Подготовьте индекс задания")

        if row.error:
            return

        ids = set()
        for feature in row.features:
            ids.update(self.postings[feature])

        for sid in sorted(ids):
            other = self.repository.get(sid)
            if other is not None and eligible(query, other):
                yield other

    def pairs(self, assignment_id: str) -> Iterator[tuple[Submission, Submission]]:
        for sid in sorted(self._features):
            left = self.repository.get(sid)
            if left is None or left.assignment_id != assignment_id:
                continue
            for right in self.candidates(left):
                if sid < right.submission_id:
                    yield left, right


class SearchRegistry:
    def __init__(self) -> None:
        self._factories: dict[
            str, Callable[[SubmissionRepository], CandidateSearch]
        ] = {}

    def register(
        self, name: str, factory: Callable[[SubmissionRepository], CandidateSearch]
    ) -> None:
        if not name.strip() or name in self._factories:
            raise ValueError("Требуется непустое уникальное имя стратегии")
        self._factories[name] = factory

    def create(self, name: str, repository: SubmissionRepository) -> CandidateSearch:
        try:
            factory = self._factories[name]
        except KeyError as exc:
            raise ValueError(f"Неизвестная стратегия {name}") from exc
        return factory(repository)
