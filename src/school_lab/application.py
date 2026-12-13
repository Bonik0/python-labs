from dataclasses import dataclass

from school_lab.analyzers import AnalyzerRegistry, LengthAnalyzer, TemplateAnalyzer
from school_lab.repositories import InMemorySubmissionRepository
from school_lab.services import AnalysisService, SubmissionService


@dataclass(frozen=True, slots=True)
class Application:
    repository: InMemorySubmissionRepository
    submission_service: SubmissionService
    analysis_service: AnalysisService


def build_application() -> Application:
    repository = InMemorySubmissionRepository()
    registry = AnalyzerRegistry()
    registry.register("length", LengthAnalyzer)
    registry.register("template", TemplateAnalyzer)
    return Application(
        repository,
        SubmissionService(repository),
        AnalysisService(repository, registry),
    )
