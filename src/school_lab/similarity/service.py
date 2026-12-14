from collections.abc import Iterable, Iterator
from heapq import nsmallest

from school_lab.errors import AnalysisFailure
from school_lab.models import AnalysisContext, Submission
from school_lab.repositories import SubmissionRepository
from school_lab.similarity.analyzer import SimilarityAnalyzer
from school_lab.similarity.cache import FeatureCache
from school_lab.similarity.models import PairReport, SubmissionFeatures
from school_lab.similarity.retrieval import CandidateSearch, eligible


class SimilarityService:
    def __init__(
        self,
        repository: SubmissionRepository,
        cache: FeatureCache,
        search: CandidateSearch,
        analyzer: SimilarityAnalyzer,
    ) -> None:
        self.repository = repository
        self.cache = cache
        self.search = search
        self.analyzer = analyzer

    def _get(self, submission_id: str, context: AnalysisContext) -> Submission:
        item = self.repository.get(submission_id)
        if item is None:
            raise AnalysisFailure(f"Неизвестная сдача {submission_id!r}")
        if item.assignment_id != context.assignment.assignment_id:
            raise AnalysisFailure(
                f"Сдача {submission_id!r} относится к другому заданию"
            )
        return item

    def _get_features(
        self,
        item: Submission,
        context: AnalysisContext,
        analyzer: SimilarityAnalyzer,
    ) -> SubmissionFeatures:
        features = self.cache.get(item, context, analyzer.config)
        if features is None:
            features = analyzer.extract_features(
                item, context.assignment.allowed_template
            )
            self.cache.put(item, context, analyzer.config, features)
        return features

    def prepare_assignment(self, context: AnalysisContext) -> None:
        for item in self.repository.iter_by_assignment(
            context.assignment.assignment_id
        ):
            self._get_features(item, context, self.analyzer)

    def _results(
        self, pairs: Iterable[tuple[Submission, Submission]], context: AnalysisContext
    ) -> Iterator[PairReport]:
        for left, right in pairs:
            left_features = self._get_features(left, context, self.analyzer)
            right_features = self._get_features(right, context, self.analyzer)
            result = self.analyzer.compare_features(left_features, right_features)
            yield PairReport(
                left_submission_id=left.submission_id,
                right_submission_id=right.submission_id,
                assignment_id=context.assignment.assignment_id,
                analyzer_id=self.analyzer.config.method,
                analyzer_version=self.analyzer.config.version,
                config_hash=self.cache.config_hash(context, self.analyzer.config),
                result=result,
            )

    def compare(
        self,
        left_submission_id: str,
        right_submission_id: str,
        context: AnalysisContext,
    ) -> PairReport:
        left, right = (
            self._get(left_submission_id, context),
            self._get(right_submission_id, context),
        )
        if not eligible(left, right):
            raise AnalysisFailure("Требуются разные сдачи разных студентов")
        return next(self._results([(left, right)], context))

    def compare_assignment(self, context: AnalysisContext) -> Iterator[PairReport]:
        return self._results(
            self.search.pairs(context.assignment.assignment_id), context
        )

    def top_k(
        self, submission_id: str, context: AnalysisContext, k: int = 3
    ) -> list[PairReport]:
        if k < 1:
            raise ValueError("k должен быть положительным")
        query = self._get(submission_id, context)
        features = self._get_features(query, context, self.analyzer)
        if features.error:
            raise AnalysisFailure(f"{submission_id}: {features.error}")
        pairs = ((query, other) for other in self.search.candidates(query))
        ranked = (
            report
            for report in self._results(pairs, context)
            if report.result.score is not None
        )
        return nsmallest(
            k,
            ranked,
            key=lambda report: (-report.result.score, report.right_submission_id),
        )
