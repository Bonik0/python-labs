import asyncio
import json
import logging

from asyncpg import PostgresError
from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import State

from school_lab.api.auth import Principal
from school_lab.jobs.retry import RetryPolicy
from school_lab.jobs.utils import transient
from school_lab.models import AnalysisContext, Submission


def jobs_ready(state: State) -> bool:
    return state.initialized and state.jobs.ready


async def is_ready(state: State) -> bool:
    if not jobs_ready(state):
        return False

    try:
        async with asyncio.timeout(1):
            async with state.sessions() as session:
                await session.execute(text("SELECT 1"))
    except Exception as exc:
        if not transient(exc):
            raise
        return False
    return True


def require_jobs_ready(request: Request) -> None:
    if not jobs_ready(request.app.state):
        raise HTTPException(503, "unavailable")


async def accessible(
    request: Request, user: Principal, submission_id: str
) -> Submission:
    submission = await request.app.state.submissions.get(submission_id)
    if submission is None or not user.can_read(submission):
        raise HTTPException(404)
    return submission


async def accessible_decisions(
    request: Request, user: Principal, report_id: str
) -> None:
    submission_id = await request.app.state.decisions.report_submission_id(report_id)
    if submission_id is None:
        raise HTTPException(404)
    await accessible(request, user, submission_id)


async def recover(app: FastAPI, logger: logging.Logger, retry: RetryPolicy) -> None:
    for attempt in range(1, retry.max_attempts + 1):
        try:
            contexts = (AnalysisContext(a) for a in app.state.assignments.values())
            await app.state.jobs.recover_jobs(contexts)
        except Exception as exc:
            if not transient(exc) or attempt == retry.max_attempts:
                logger.error(
                    json.dumps(
                        {
                            "event": "recovery_failed",
                            "error_code": type(exc).__name__,
                        }
                    )
                )
                return
            logger.warning('{"event":"startup","error_code":"db_unavailable"}')
            await retry.pause(attempt)
        else:
            app.state.initialized = True
            return


async def log_summary(app: FastAPI, logger: logging.Logger) -> None:
    if not app.state.initialized:
        return

    try:
        summary = await app.state.jobs.summary()
    except (OSError, PostgresError, SQLAlchemyError) as exc:
        logger.warning(
            json.dumps({"event": "summary_failed", "error_code": type(exc).__name__})
        )
    else:
        logger.info(json.dumps(summary))
