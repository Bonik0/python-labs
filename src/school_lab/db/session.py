import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import URL, Engine, create_engine, make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session, sessionmaker

SessionFactory = async_sessionmaker[AsyncSession]
SyncSessionFactory = sessionmaker[Session]


def database_url() -> str | URL:
    return os.getenv("DATABASE_URL") or URL.create(
        "postgresql+asyncpg",
        username="school",
        password=os.environ["POSTGRES_PASSWORD"],
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv("POSTGRES_PORT", "55432")),
        database="school",
    )


def connect(url: str | URL) -> tuple[AsyncEngine, SessionFactory]:
    engine = create_async_engine(url, hide_parameters=True, connect_args={"timeout": 3})
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def connect_sync(url: str | URL) -> tuple[Engine, SyncSessionFactory]:
    sync_url = make_url(url).set(drivername="postgresql+psycopg")
    engine = create_engine(sync_url, hide_parameters=True)
    return engine, sessionmaker(engine)


@asynccontextmanager
async def database_sessions(
    url: str | URL,
) -> AsyncIterator[tuple[SessionFactory, SyncSessionFactory]]:
    engine, sessions = connect(url)
    try:
        sync_engine, sync_sessions = connect_sync(url)
        try:
            yield sessions, sync_sessions
        finally:
            await asyncio.to_thread(sync_engine.dispose)
    finally:
        await engine.dispose()
