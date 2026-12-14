from dataclasses import asdict
from typing import Protocol

from school_lab.hashing import stable_hash, submission_hash
from school_lab.models import AnalysisContext, Submission
from school_lab.similarity.models import CacheKey, SimilarityConfig, SubmissionFeatures


class FeatureCache(Protocol):
    def config_hash(
        self, context: AnalysisContext, config: SimilarityConfig
    ) -> str: ...

    def get(
        self, submission: Submission, context: AnalysisContext, config: SimilarityConfig
    ) -> SubmissionFeatures | None: ...

    def put(
        self,
        submission: Submission,
        context: AnalysisContext,
        config: SimilarityConfig,
        features: SubmissionFeatures,
    ) -> None: ...


class InMemoryFeatureCache:
    def __init__(self) -> None:
        self._items: dict[CacheKey, SubmissionFeatures] = {}

    @staticmethod
    def config_hash(context: AnalysisContext, config: SimilarityConfig) -> str:
        return stable_hash(
            {"context": context.config_payload(), "analyzer": asdict(config)}
        )

    def _key_for(
        self, submission: Submission, context: AnalysisContext, config: SimilarityConfig
    ) -> CacheKey:
        return CacheKey(submission_hash(submission), self.config_hash(context, config))

    def get(
        self, submission: Submission, context: AnalysisContext, config: SimilarityConfig
    ) -> SubmissionFeatures | None:
        return self._items.get(self._key_for(submission, context, config))

    def put(
        self,
        submission: Submission,
        context: AnalysisContext,
        config: SimilarityConfig,
        features: SubmissionFeatures,
    ) -> None:
        self._items[self._key_for(submission, context, config)] = features
