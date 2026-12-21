import logging
from dataclasses import dataclass

from school_lab.analyzers import AnalyzerRegistry, LengthAnalyzer, TemplateAnalyzer
from school_lab.jobs.executor import JobExecutor
from school_lab.jobs.logger import JobLogger
from school_lab.jobs.repository import InMemoryJobRepository
from school_lab.jobs.retry import RetryPolicy
from school_lab.jobs.service import JobService
from school_lab.repositories import (
    AsyncInMemorySubmissionRepository,
    InMemorySubmissionRepository,
    SubmissionRepository,
    ThreadSafeInMemorySubmissionRepository,
)
from school_lab.services import AnalysisService, SubmissionService
from school_lab.similarity.adapter import SimilarityAnalysisAdapter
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


def create_similarity_service(
    repository: SubmissionRepository,
    *,
    search: str,
    threshold: float | None,
    config: SimilarityConfig,
) -> SimilarityService:
    search_registry = SearchRegistry()
    search_registry.register("full", FullScanCandidates)
    search_registry.register("index", InvertedIndexCandidates)

    return SimilarityService(
        repository,
        cache=InMemoryFeatureCache(),
        search_registry=search_registry,
        search=search,
        threshold=threshold,
        analyzer=TokenJaccardAnalyzer(config),
    )


def build_application(
    search: str = "full",
    threshold: float | None = 0.6,
) -> Application:
    repository = ThreadSafeInMemorySubmissionRepository()
    analyzer_registry = build_registry(repository, search, threshold)
    similarity_service = create_similarity_service(
        repository, search=search, threshold=threshold, config=SimilarityConfig()
    )
    return Application(
        repository,
        SubmissionService(repository),
        AnalysisService(repository, analyzer_registry),
        similarity_service,
    )


def build_registry(
    repository: SubmissionRepository,
    search: str = "full",
    threshold: float | None = 0.6,
) -> AnalyzerRegistry:
    analyzer_registry = AnalyzerRegistry()
    analyzer_registry.register("length", LengthAnalyzer)
    analyzer_registry.register("template", TemplateAnalyzer)

    config = SimilarityConfig()
    analyzer_registry.register(
        config.method,
        lambda: SimilarityAnalysisAdapter(
            create_similarity_service(
                repository, search=search, threshold=threshold, config=config
            )
        ),
        version=config.version,
    )
    return analyzer_registry


def build_analysis_service(repository: SubmissionRepository) -> AnalysisService:
    registry = build_registry(repository)
    return AnalysisService(repository, registry)


def build_job_service(
    app: Application,
    *,
    retry: RetryPolicy,
    concurrency_limit: int = 3,
    queue_limit: int = 20,
    timeout_seconds: float = 30.0,
) -> JobService:
    repository = InMemoryJobRepository()
    executor = JobExecutor(
        repository,
        app.analysis_service,
        logger=JobLogger(
            logging.getLogger("uvicorn.error.jobs"),
            app.analysis_service.registry.versions(),
        ),
        retry=retry,
        concurrency_limit=concurrency_limit,
        queue_limit=queue_limit,
        timeout_seconds=timeout_seconds,
    )
    submissions = AsyncInMemorySubmissionRepository(app.repository)
    return JobService(submissions, repository, executor)
