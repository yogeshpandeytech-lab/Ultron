import asyncio
from collections.abc import AsyncIterator

import pyodbc
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings


async def _configure_pyodbc_connection(conn: pyodbc.Connection) -> None:
    """Runs right after aioodbc creates the raw pyodbc connection, before it's wrapped."""
    conn.setencoding(encoding="utf-8")
    # INBOUND — how bytes coming back from DB are decoded, split by column type.
    conn.setdecoding(pyodbc.SQL_CHAR, encoding="cp1252")     # VARCHAR/CHAR columns
    conn.setdecoding(pyodbc.SQL_WCHAR, encoding="utf-16le")  


engine = create_async_engine(
    settings.MSSQL_DATABASE_URL,
    echo=settings.SQL_ECHO,
    future=True,
    pool_size=10,
    max_overflow=20,
    pool_pre_ping=True,
    pool_recycle=1800,
    connect_args={"after_created": _configure_pyodbc_connection},
)
SessionMaker = async_sessionmaker(engine, expire_on_commit=False)


async def get_db() -> AsyncIterator[AsyncSession]:
    async with SessionMaker() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


_DEADLOCK_CODE = "40001"


async def read_with_deadlock_retry(session: AsyncSession, statement, attempts: int = 3):
    """Run a read-only query, trying again when SQL Server picks it as a deadlock victim.

    A read that collides with a contact being saved at the same moment is cancelled by SQL Server;
    the same read a moment later succeeds, so the user should not see an error for it.
    """
    from sqlalchemy.exc import DBAPIError

    for attempt in range(1, attempts + 1):
        try:
            return await session.execute(statement)
        except DBAPIError as exc:
            if _DEADLOCK_CODE not in str(exc.orig) or attempt == attempts:
                raise
            await session.rollback()
            await asyncio.sleep(0.1 * attempt)
