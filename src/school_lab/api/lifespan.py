import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI

from school_lab.api.auth import Principal
from school_lab.api.dependencies import build_services, load_tokens
from school_lab.api.utils import log_summary, recover
from school_lab.assignments import load_assignments
from school_lab.db.session import database_sessions, database_url
from school_lab.jobs.retry import RetryPolicy

LOGGER = logging.getLogger("uvicorn.error.jobs")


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
    app.state.tokens = tokens if tokens is not None else load_tokens()
    app.state.assignments = load_assignments(Path("data/assignments.json"))
    app.state.initialized = False
    db_url = url or database_url()

    async with database_sessions(db_url) as (sessions, sync_sessions):
        submissions, jobs, decisions = build_services(
            sessions,
            sync_sessions,
            logger=LOGGER,
            concurrency_limit=concurrency_limit,
            queue_limit=queue_limit,
            timeout_seconds=timeout_seconds,
        )
        app.state.sessions = sessions
        app.state.submissions = submissions
        app.state.jobs = jobs
        app.state.decisions = decisions

        async with jobs:
            task = asyncio.create_task(recover(app, logger=LOGGER, retry=RetryPolicy()))
            try:
                yield
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        await log_summary(app, logger=LOGGER)
