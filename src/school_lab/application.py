from dataclasses import dataclass

from school_lab.analyzers import AnalyzerRegistry, LengthAnalyzer, TemplateAnalyzer
from school_lab.repositories import InMemorySubmissionRepository
from school_lab.services import AnalysisService, SubmissionService
from school_lab.similarity.analyzer import TokenJaccardAnalyzer
from school_lab.similarity.cache import InMemoryFeatureCache
from school_lab.similarity.models import SimilarityConfig
from school_lab.similarity.retrieval import (
    FullScanCandidates,
    InvertedIndexCandidates,
    SearchRegistry,
)
from school_lab.similarity.service import SimilarityService


@dataclass(frozen=True, slots=True)
class Application:
    repository: InMemorySubmissionRepository
    submission_service: SubmissionService
    analysis_service: AnalysisService
    similarity_service: SimilarityService


DEFAULT_THRESHOLD = 0.6


def build_application(
    search: str = "full",
    threshold: float | None = DEFAULT_THRESHOLD,
) -> Application:
    repository = InMemorySubmissionRepository()
    analyzer_registry = AnalyzerRegistry()
    analyzer_registry.register("length", LengthAnalyzer)
    analyzer_registry.register("template", TemplateAnalyzer)

    search_registry = SearchRegistry()
    search_registry.register("full", FullScanCandidates)
    search_registry.register("index", InvertedIndexCandidates)

    return Application(
        repository,
        SubmissionService(repository),
        AnalysisService(repository, analyzer_registry),
        SimilarityService(
            repository,
            cache=InMemoryFeatureCache(),
            search_registry=search_registry,
            search=search,
            threshold=threshold,
            analyzer=TokenJaccardAnalyzer(SimilarityConfig()),
        ),
    )
