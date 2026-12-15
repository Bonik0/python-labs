from functools import partial

from fastapi import FastAPI

from school_lab.api.auth import Principal
from school_lab.api.error_handlers import register_error_handlers
from school_lab.api.lifespan import lifespan
from school_lab.api.routes import router


def create_app(
    *,
    url: str | None = None,
    tokens: dict[str, Principal] | None = None,
    concurrency_limit: int = 3,
    queue_limit: int = 20,
    timeout_seconds: float = 30,
) -> FastAPI:
    app = FastAPI(
        lifespan=partial(
            lifespan,
            url=url,
            tokens=tokens,
            concurrency_limit=concurrency_limit,
            queue_limit=queue_limit,
            timeout_seconds=timeout_seconds,
        )
    )
    app.include_router(router)
    register_error_handlers(app)
    return app
