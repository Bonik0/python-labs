from school_lab.analyzers import make_report
from school_lab.errors import AnalysisFailure
from school_lab.models import AnalysisContext, AnalysisReport, Finding, Submission
from school_lab.similarity.service import InvalidSourceError, SimilarityService


class SimilarityAnalysisAdapter:
    """Собирает отчёт по одной сдаче из результатов парного сравнения."""

    def __init__(self, service: SimilarityService, k: int = 3) -> None:
        if k < 1:
            raise ValueError("k должен быть положительным")
        self.service = service
        self.k = k

    @property
    def analyzer_id(self) -> str:
        return self.service.analyzer.config.method

    @property
    def analyzer_version(self) -> str:
        return self.service.analyzer.config.version

    def analyze(
        self, submission: Submission, context: AnalysisContext
    ) -> AnalysisReport:
        if self.service.repository.get(submission.submission_id) != submission:
            raise AnalysisFailure("Версия сдачи не совпадает с сохранённой")

        self.service.prepare_assignment(context)
        try:
            pairs = self.service.top_k(submission.submission_id, context, self.k)
        except InvalidSourceError as exc:
            error = Finding(
                kind="processing_error",
                score=None,
                evidence=(),
                explanation=str(exc),
            )
            return make_report(
                submission, context, self.analyzer_id, self.analyzer_version, (error,)
            )

        findings = tuple(
            Finding(
                kind="similarity",
                score=pair.result.score,
                evidence=tuple(match.left for match in pair.result.evidence),
                explanation=f"Сравнение с {pair.right_submission_id}. {pair.result.explanation}",
            )
            for pair in pairs
        )
        return make_report(
            submission,
            context,
            self.analyzer_id,
            self.analyzer_version,
            findings,
            review_required=any(pair.review_required for pair in pairs),
        )
