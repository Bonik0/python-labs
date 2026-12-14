import tokenize
from collections import defaultdict
from types import MappingProxyType
from typing import Protocol

from school_lab.models import Evidence, Submission
from school_lab.similarity import tokens
from school_lab.similarity.comparison import feature_location, jaccard
from school_lab.similarity.models import (
    Feature,
    MatchEvidence,
    Occurrence,
    PairResult,
    SimilarityConfig,
    SubmissionFeatures,
)
from school_lab.templates import template_ranges


class SimilarityAnalyzer(Protocol):
    @property
    def config(self) -> SimilarityConfig: ...

    def extract_features(
        self, submission: Submission, template: str
    ) -> SubmissionFeatures: ...

    def compare_features(
        self, left: SubmissionFeatures, right: SubmissionFeatures
    ) -> PairResult: ...


class TokenJaccardAnalyzer:
    def __init__(self, config: SimilarityConfig) -> None:
        self._config = config

    @property
    def config(self) -> SimilarityConfig:
        return self._config

    def extract_features(
        self, submission: Submission, template: str
    ) -> SubmissionFeatures:
        ranges = template_ranges(submission.code, template)

        try:
            source = tokens.source_tokens(submission.code)
        except (SyntaxError, tokenize.TokenError) as exc:
            return SubmissionFeatures(
                submission_id=submission.submission_id,
                template_ranges=ranges,
                error=f"Некорректный Python: {exc}",
            )
        except RecursionError:
            return SubmissionFeatures(
                submission_id=submission.submission_id,
                template_ranges=ranges,
                error="Превышена допустимая глубина синтаксического дерева",
            )

        index: dict[Feature, list[Occurrence]] = defaultdict(list)

        for occurrence in tokens.ngram_occurrences(source, self.config.n):
            if not tokens.overlaps(occurrence.start_line, occurrence.end_line, ranges):
                index[occurrence.feature].append(occurrence)

        return SubmissionFeatures(
            submission_id=submission.submission_id,
            template_ranges=ranges,
            occurrences=MappingProxyType(
                {key: tuple(items) for key, items in index.items()}
            ),
        )

    def compare_features(
        self, left: SubmissionFeatures, right: SubmissionFeatures
    ) -> PairResult:
        template_evidence = tuple(
            Evidence(item.submission_id, "code", start, end)
            for item in (left, right)
            for start, end in item.template_ranges
        )
        errors = [
            f"{item.submission_id}: {item.error}"
            for item in (left, right)
            if item.error
        ]
        if errors:
            return PairResult(
                status="invalid_source",
                score=None,
                explanation="|".join(errors),
                evidence=(),
                template_evidence=template_evidence,
            )

        score = jaccard(left.features, right.features)
        if score is None:
            return PairResult(
                status="insufficient_data",
                score=None,
                explanation="После исключения шаблона у обеих сдач нет полных окон.",
                evidence=(),
                template_evidence=template_evidence,
            )

        common = sorted(left.features & right.features)
        evidence = tuple(
            MatchEvidence(
                feature,
                feature_location(left, feature),
                feature_location(right, feature),
            )
            for feature in common[: self.config.evidence_limit]
        )
        return PairResult(
            status="ok",
            score=score,
            explanation=f"Общих признаков вне шаблона: {len(common)}. Сходство не доказывает нарушение.",
            evidence=evidence,
            template_evidence=template_evidence,
        )
