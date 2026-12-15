import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from pydantic import TypeAdapter

from school_lab.api.auth import Principal
from school_lab.application import build_analysis_service
from school_lab.assignments import load_assignments
from school_lab.db.session import connect, connect_sync, database_url
from school_lab.jobs.executor import JobExecutor
from school_lab.jobs.repository import PostgresJobRepository
from school_lab.jobs.service import JobService
from school_lab.repositories import (
    PostgresSubmissionRepository,
    SyncPostgresSubmissionRepository,
)
from school_lab.services import AsyncSubmissionService


@asynccontextmanager
async def lifespan(
    app: FastAPI,
    *,
    url: str | None,
    tokens: dict[str, Principal] | None,
    concurrency_limit: int,
    queue_limit: int,
    timeout_seconds: float,
) -> AsyncIterator[None]:
    load_dotenv()
    app.state.tokens = (
        tokens
        if tokens is not None
        else TypeAdapter(dict[str, Principal]).validate_json(os.environ["AUTH_TOKENS"])
    )
    app.state.assignments = load_assignments(Path("data/assignments.json"))
    db_url = url or database_url()
    engine, sessions = connect(db_url)
    try:
        sync_engine, sync_sessions = connect_sync(db_url)
        try:
            submissions = PostgresSubmissionRepository(sessions)
            repository = PostgresJobRepository(sessions)
            analysis_service = build_analysis_service(
                SyncPostgresSubmissionRepository(sync_sessions)
            )
            executor = JobExecutor(
                repository,
                analysis_service,
                concurrency_limit=concurrency_limit,
                queue_limit=queue_limit,
                timeout_seconds=timeout_seconds,
            )
            app.state.submissions = AsyncSubmissionService(submissions)
            async with JobService(submissions, repository, executor) as jobs:
                app.state.jobs = jobs
                yield
        finally:
            await asyncio.to_thread(sync_engine.dispose)
    finally:
        await engine.dispose()
