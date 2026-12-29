"""Alembic migration environment (async engine)."""

import asyncio
from logging.config import fileConfig
from typing import Literal

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config
from sqlalchemy.schema import SchemaItem

from myntos.core.config import get_settings
from myntos.db.base import Base
from myntos.db.models import load_all_core_models
from myntos.db.session import direct_migration_url, is_pooled_database_url

# Imported for the side effect of registering every core table on Base.metadata,
# which autogenerate diffs against. The single list lives in myntos.db.models.
load_all_core_models()

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Escape '%' for ConfigParser interpolation so URL-encoded characters in
# PostgreSQL passwords (e.g. %40, %2F, %25) never crash `alembic upgrade head`.
_migration_url = direct_migration_url(get_settings().database_url)
config.set_main_option("sqlalchemy.url", _migration_url.replace("%", "%%"))

target_metadata = Base.metadata


def include_object(
    obj: SchemaItem,
    name: str | None,
    type_: Literal[
        "schema",
        "table",
        "column",
        "index",
        "unique_constraint",
        "foreign_key_constraint",
    ],
    reflected: bool,
    compare_to: SchemaItem | None,
) -> bool:
    """Keep core autogenerate diffs away from plugin-owned ``ki_*`` tables."""
    del obj, reflected, compare_to
    return not (
        type_ == "table"
        and name is not None
        and (name.startswith("ki_") or name == "alembic_version_ki")
    )


def run_migrations_offline() -> None:
    """Emit SQL to stdout instead of connecting ('alembic upgrade --sql')."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        include_object=include_object,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    url = config.get_main_option("sqlalchemy.url") or ""
    connect_args: dict[str, object] = (
        {"statement_cache_size": 0} if is_pooled_database_url(url) else {}
    )
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        connect_args=connect_args,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
