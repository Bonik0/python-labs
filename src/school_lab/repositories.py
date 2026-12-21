from collections.abc import Iterator
from threading import Lock
from typing import Protocol

from sqlalchemy import Select, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.sql.dml import ReturningInsert

from school_lab.db.models import DecisionRow, JobRow, ReportRow, SubmissionRow
from school_lab.db.session import SessionFactory, SyncSessionFactory
from school_lab.hashing import submission_hash
from school_lab.models import (
    Submission,
    SubmissionPayload,
    TeacherDecision,
    TeacherDecisionRecord,
)


def _assignment_payloads(assignment_id: str) -> Select[tuple[dict]]:
    return (
        select(SubmissionRow.payload)
        .where(SubmissionRow.assignment_id == assignment_id)
        .order_by(SubmissionRow.submission_id)
    )


def _insert_submission(submission: Submission) -> ReturningInsert[tuple[str]]:
    return (
        insert(SubmissionRow)
        .values(
            submission_id=submission.submission_id,
            student_id=submission.student_id,
            assignment_id=submission.assignment_id,
            submission_hash=submission_hash(submission),
            payload=SubmissionPayload(root=submission).model_dump(mode="json"),
        )
        .on_conflict_do_nothing()
        .returning(SubmissionRow.submission_id)
    )


class SubmissionRepository(Protocol):
    def iter_by_assignment(self, assignment_id: str) -> Iterator[Submission]: ...

    def get(self, submission_id: str) -> Submission | None: ...
    def add_if_absent(self, submission: Submission) -> Submission | None:
        """Сохранить сдачу или вернуть ранее сохранённую."""


class AsyncSubmissionRepository(Protocol):
    async def get(self, submission_id: str) -> Submission | None: ...
    async def add_if_absent(self, submission: Submission) -> Submission | None: ...
    async def list_by_assignment(self, assignment_id: str) -> list[Submission]: ...


class DecisionRepository(Protocol):
    async def report_submission_id(self, report_id: str) -> str | None: ...

    async def add(self, decision: TeacherDecision) -> TeacherDecision: ...

    async def list_by_report(self, report_id: str) -> list[TeacherDecision]: ...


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


class ThreadSafeInMemorySubmissionRepository(InMemorySubmissionRepository):
    def __init__(self) -> None:
        super().__init__()
        self._lock = Lock()

    def get(self, submission_id: str) -> Submission | None:
        with self._lock:
            return super().get(submission_id)

    def add_if_absent(self, submission: Submission) -> Submission | None:
        with self._lock:
            return super().add_if_absent(submission)

    def __len__(self) -> int:
        with self._lock:
            return super().__len__()

    def iter_by_assignment(self, assignment_id: str) -> Iterator[Submission]:
        with self._lock:
            snapshot = tuple(super().iter_by_assignment(assignment_id))
        return iter(snapshot)


class AsyncInMemorySubmissionRepository:
    def __init__(self, repository: SubmissionRepository) -> None:
        self.repository = repository

    async def get(self, submission_id: str) -> Submission | None:
        return self.repository.get(submission_id)

    async def add_if_absent(self, submission: Submission) -> Submission | None:
        return self.repository.add_if_absent(submission)

    async def list_by_assignment(self, assignment_id: str) -> list[Submission]:
        return list(self.repository.iter_by_assignment(assignment_id))


class PostgresSubmissionRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self.sessions = sessions

    async def get(self, submission_id: str) -> Submission | None:
        async with self.sessions() as session:
            row = await session.get(SubmissionRow, submission_id)
            return (
                SubmissionPayload.model_validate(row.payload).to_domain()
                if row
                else None
            )

    async def add_if_absent(self, submission: Submission) -> Submission | None:
        async with self.sessions.begin() as session:
            submission_id = await session.scalar(_insert_submission(submission))

            if submission_id is not None:
                return None

            previous = await session.get(SubmissionRow, submission.submission_id)
            return SubmissionPayload.model_validate(previous.payload).to_domain()

    async def list_by_assignment(self, assignment_id: str) -> list[Submission]:
        async with self.sessions() as session:
            rows = await session.scalars(_assignment_payloads(assignment_id))
            return [SubmissionPayload.model_validate(row).to_domain() for row in rows]


class SyncPostgresSubmissionRepository:
    def __init__(self, sessions: SyncSessionFactory) -> None:
        self.sessions = sessions

    def get(self, submission_id: str) -> Submission | None:
        with self.sessions() as session:
            row = session.get(SubmissionRow, submission_id)
            if row is None:
                return None
            return SubmissionPayload.model_validate(row.payload).to_domain()

    def iter_by_assignment(self, assignment_id: str) -> Iterator[Submission]:
        with self.sessions() as session:
            rows = session.scalars(_assignment_payloads(assignment_id)).all()
        return (SubmissionPayload.model_validate(row).to_domain() for row in rows)

    def add_if_absent(self, submission: Submission) -> Submission | None:
        with self.sessions.begin() as session:
            if session.scalar(_insert_submission(submission)) is not None:
                return None

            previous = session.get(SubmissionRow, submission.submission_id)
            return SubmissionPayload.model_validate(previous.payload).to_domain()


class PostgresDecisionRepository:
    def __init__(self, sessions: SessionFactory) -> None:
        self.sessions = sessions

    async def report_submission_id(self, report_id: str) -> str | None:
        async with self.sessions() as session:
            return await session.scalar(
                select(JobRow.submission_id)
                .join(ReportRow)
                .where(ReportRow.report_id == report_id)
            )

    async def add(self, decision: TeacherDecision) -> TeacherDecision:
        record = TeacherDecisionRecord.model_validate(decision)
        async with self.sessions.begin() as session:
            session.add(DecisionRow(**record.model_dump()))
        return decision

    async def list_by_report(self, report_id: str) -> list[TeacherDecision]:
        async with self.sessions() as session:
            rows = await session.scalars(
                select(DecisionRow)
                .where(DecisionRow.report_id == report_id)
                .order_by(DecisionRow.created_at, DecisionRow.decision_id)
            )
            return [
                TeacherDecisionRecord.model_validate(row).to_domain() for row in rows
            ]
