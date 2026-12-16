"""Alembic async env — reads DATABASE_URL / MSSQL_DATABASE_URL from app settings, targets db/tables.py."""
import asyncio
from logging.config import fileConfig

from alembic import context
from alembic.ddl.impl import DefaultImpl
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import pool, Table, MetaData, Column, String, PrimaryKeyConstraint

from app.config import settings
from app.db.tables import Base

# Customize alembic_version table so version_num is VARCHAR(64) on all databases (prevents truncation on MSSQL)
def _custom_version_table_impl(
    self,
    *,
    version_table: str,
    version_table_schema: str | None,
    version_table_pk: bool,
    **kw,
) -> Table:
    vt = Table(
        version_table,
        MetaData(),
        Column("version_num", String(64), nullable=False),
        schema=version_table_schema,
    )
    if version_table_pk:
        vt.append_constraint(PrimaryKeyConstraint("version_num", name=f"{version_table}_pkc"))
    return vt

DefaultImpl.version_table_impl = _custom_version_table_impl

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

x_args = context.get_x_argument(as_dictionary=True)
db_url = x_args.get("db_url") or config.get_main_option("sqlalchemy.url") or (settings.MSSQL_DATABASE_URL if settings.STORE_BACKEND == "sql" else getattr(settings, "DATABASE_URL", settings.MSSQL_DATABASE_URL))
config.set_main_option("sqlalchemy.url", db_url.replace("%", "%%"))
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(url=db_url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    connectable = create_async_engine(db_url, poolclass=pool.NullPool)
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
