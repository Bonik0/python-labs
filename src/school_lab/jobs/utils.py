from asyncpg import PostgresConnectionError
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout


def transient(error: BaseException) -> bool:
    if isinstance(error, DBAPIError):
        code = getattr(error.orig, "sqlstate", None)
        return (
            error.connection_invalidated
            or (isinstance(error, OperationalError) and not code)
            or bool(
                code and (code.startswith("08") or code in {"40001", "40P01", "57P03"})
            )
        )
    return isinstance(
        error, (ConnectionError, TimeoutError, PoolTimeout, PostgresConnectionError)
    )
