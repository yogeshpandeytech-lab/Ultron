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
    echo=settings.DEBUG,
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
