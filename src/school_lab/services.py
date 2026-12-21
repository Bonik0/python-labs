from school_lab.analyzers import AnalyzerRegistry, validate_report
from school_lab.errors import AnalysisFailure, InvalidDecisionError, SubmissionError
from school_lab.hashing import submission_hash
from school_lab.models import (
    Acceptance,
    AnalysisContext,
    AnalysisReport,
    DecisionOutcome,
    Submission,
    TeacherDecision,
)
from school_lab.repositories import (
    AsyncSubmissionRepository,
    DecisionRepository,
    SubmissionRepository,
)


def acceptance(submission: Submission, previous: Submission | None) -> Acceptance:
    digest = submission_hash(submission)
    if previous is None:
        return Acceptance("accepted", submission, digest)
    if submission_hash(previous) != digest:
        raise SubmissionError(
            "conflict", "submission_id", "Для новой версии требуется новый ID"
        )
    return Acceptance("duplicate", previous, digest)


class SubmissionService:
    def __init__(self, repository: SubmissionRepository) -> None:
        self.repository = repository

    def accept(self, submission: Submission) -> Acceptance:
        return acceptance(submission, self.repository.add_if_absent(submission))


class AsyncSubmissionService:
    def __init__(self, repository: AsyncSubmissionRepository) -> None:
        self._repository = repository

    async def get(self, submission_id: str) -> Submission | None:
        return await self._repository.get(submission_id)

    async def accept(self, submission: Submission) -> Acceptance:
        return acceptance(submission, await self._repository.add_if_absent(submission))


class AnalysisService:
    def __init__(
        self, repository: SubmissionRepository, registry: AnalyzerRegistry
    ) -> None:
        self.repository = repository
        self.registry = registry

    def get_submission_for_analysis(
        self, submission_id: str, context: AnalysisContext
    ) -> Submission:
        return self.validate_submission_for_analysis(
            self.repository.get(submission_id), context
        )

    @staticmethod
    def validate_submission_for_analysis(
        submission: Submission | None, context: AnalysisContext
    ) -> Submission:
        if submission is None:
            raise AnalysisFailure("Анализ возможен после приёма сдачи")
        if submission.assignment_id != context.assignment.assignment_id:
            raise AnalysisFailure("Требуется контекст соответствующего задания")
        return submission

    def run(
        self, submission_id: str, analyzer_name: str, context: AnalysisContext
    ) -> AnalysisReport:
        value = self.get_submission_for_analysis(submission_id, context)
        analyzer = self.registry.create(analyzer_name)
        report = analyzer.analyze(value, context)
        validate_report(report, value, context)
        if (
            report.analyzer_id != analyzer.analyzer_id
            or report.analyzer_version != analyzer.analyzer_version
        ):
            raise AnalysisFailure("Отчёт не соответствует вызванному анализатору")
        return report


class DecisionService:
    def __init__(self, repository: DecisionRepository) -> None:
        self._repository = repository

    async def create(
        self,
        report_id: str,
        teacher_id: str,
        outcome: DecisionOutcome,
        rationale: str | None = None,
    ) -> TeacherDecision:
        if outcome == "policy_violation" and not (rationale or "").strip():
            raise InvalidDecisionError("Для нарушения требуется обоснование")
        decision = TeacherDecision(
            report_id=report_id,
            teacher_id=teacher_id,
            outcome=outcome,
            rationale=rationale,
        )
        return await self._repository.add(decision)

    async def list_by_report(self, report_id: str) -> list[TeacherDecision]:
        return await self._repository.list_by_report(report_id)

    async def report_submission_id(self, report_id: str) -> str | None:
        return await self._repository.report_submission_id(report_id)
