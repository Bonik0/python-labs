import os

from sqlalchemy import URL, create_engine, make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session, sessionmaker

SessionFactory = async_sessionmaker[AsyncSession]
SyncSessionFactory = sessionmaker[Session]


def database_url() -> str | URL:
    return os.getenv("DATABASE_URL") or URL.create(
        "postgresql+asyncpg",
        username="school",
        password=os.environ["POSTGRES_PASSWORD"],
        host="127.0.0.1",
        port=55432,
        database="school",
    )


def connect(url: str | URL):
    engine = create_async_engine(url, hide_parameters=True)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def connect_sync(url: str | URL):
    sync_url = make_url(url).set(drivername="postgresql+psycopg")
    engine = create_engine(sync_url, hide_parameters=True)
    return engine, sessionmaker(engine)
