import asyncio

from dotenv import load_dotenv

from alembic import context
from school_lab.db.models import Base
from school_lab.db.session import connect, database_url

load_dotenv()


def migrate(connection):
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


async def main():
    engine, _ = connect(database_url())
    try:
        async with engine.connect() as connection:
            await connection.run_sync(migrate)
    finally:
        await engine.dispose()


asyncio.run(main())
