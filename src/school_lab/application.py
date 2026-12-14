from dataclasses import dataclass

from school_lab.analyzers import AnalyzerRegistry, LengthAnalyzer, TemplateAnalyzer
from school_lab.repositories import InMemorySubmissionRepository
from school_lab.services import AnalysisService, SubmissionService
from school_lab.similarity.analyzer import TokenJaccardAnalyzer
from school_lab.similarity.cache import InMemoryFeatureCache
from school_lab.similarity.models import SimilarityConfig
from school_lab.similarity.retrieval import FullScanCandidates
from school_lab.similarity.service import SimilarityService


@dataclass(frozen=True, slots=True)
class Application:
    repository: InMemorySubmissionRepository
    submission_service: SubmissionService
    analysis_service: AnalysisService
    similarity_service: SimilarityService


def build_application() -> Application:
    repository = InMemorySubmissionRepository()
    registry = AnalyzerRegistry()
    registry.register("length", LengthAnalyzer)
    registry.register("template", TemplateAnalyzer)
    return Application(
        repository,
        SubmissionService(repository),
        AnalysisService(repository, registry),
        SimilarityService(
            repository,
            cache=InMemoryFeatureCache(),
            search=FullScanCandidates(repository),
            analyzer=TokenJaccardAnalyzer(SimilarityConfig()),
        ),
    )
