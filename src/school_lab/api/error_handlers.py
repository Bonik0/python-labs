from collections.abc import Awaitable, Callable

from asyncpg import PostgresError
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from school_lab.errors import (
    AnalysisFailure,
    ExecutorClosedError,
    IdempotencyConflict,
    InvalidDecisionError,
    JobNotFoundError,
    QueueFullError,
    SubmissionError,
)


def handler(
    code: int, detail: str
) -> Callable[[Request, Exception], Awaitable[JSONResponse]]:
    async def respond(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": detail}, status_code=code)

    return respond


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(InvalidDecisionError, handler(422, "invalid_decision"))
    app.add_exception_handler(JobNotFoundError, handler(404, "Not Found"))
    app.add_exception_handler(SubmissionError, handler(409, "conflict"))
    app.add_exception_handler(IdempotencyConflict, handler(409, "conflict"))
    app.add_exception_handler(AnalysisFailure, handler(422, "invalid_request"))
    app.add_exception_handler(QueueFullError, handler(429, "queue_full"))
    for error in (ExecutorClosedError, SQLAlchemyError, PostgresError, OSError):
        app.add_exception_handler(error, handler(503, "unavailable"))
