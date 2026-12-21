import json
import logging
import os

from pydantic import ConfigDict, TypeAdapter

from school_lab.api.auth import Principal
from school_lab.application import build_analysis_service
from school_lab.db.session import SessionFactory, SyncSessionFactory
from school_lab.jobs.executor import JobExecutor
from school_lab.jobs.logger import JobLogger
from school_lab.jobs.repository import PostgresJobRepository
from school_lab.jobs.retry import RetryPolicy
from school_lab.jobs.service import JobService
from school_lab.repositories import (
    PostgresDecisionRepository,
    PostgresSubmissionRepository,
    SyncPostgresSubmissionRepository,
)
from school_lab.services import AsyncSubmissionService, DecisionService


def load_tokens() -> dict[str, Principal]:
    tokens = json.loads(os.environ["AUTH_TOKENS"])
    if not isinstance(tokens, dict):
        raise TypeError("AUTH_TOKENS должен быть JSON-объектом")
    adapter = TypeAdapter(list[Principal], config=ConfigDict(hide_input_in_errors=True))
    principals = adapter.validate_python(list(tokens.values()))
    return dict(zip(tokens, principals, strict=True))


def build_services(
    sessions: SessionFactory,
    sync_sessions: SyncSessionFactory,
    *,
    logger: logging.Logger,
    concurrency_limit: int,
    queue_limit: int,
    timeout_seconds: float,
) -> tuple[AsyncSubmissionService, JobService, DecisionService]:
    submissions = PostgresSubmissionRepository(sessions)
    repository = PostgresJobRepository(sessions)
    analysis = build_analysis_service(SyncPostgresSubmissionRepository(sync_sessions))
    executor = JobExecutor(
        repository,
        analysis,
        logger=JobLogger(logger, analysis.registry.versions()),
        retry=RetryPolicy(),
        concurrency_limit=concurrency_limit,
        queue_limit=queue_limit,
        timeout_seconds=timeout_seconds,
    )
    return (
        AsyncSubmissionService(submissions),
        JobService(submissions, repository, executor),
        DecisionService(PostgresDecisionRepository(sessions)),
    )
