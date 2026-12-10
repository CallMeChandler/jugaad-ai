"""Alembic environment: async engine from JUGAAD_DATABASE_URL; target = app schema."""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from app.storage.schema import metadata

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)


def _url() -> str:
    # Tests pass the URL via attributes; otherwise settings (env / .env) supply it.
    url = config.attributes.get("database_url")
    if url:
        return str(url)
    from app.config import Settings

    settings = Settings()
    if not settings.database_url_value:
        raise SystemExit("Set JUGAAD_DATABASE_URL (postgresql+asyncpg://...) to run migrations.")
    return settings.database_url_value


def _run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _main() -> None:
    engine = create_async_engine(_url())
    try:
        async with engine.connect() as conn:
            await conn.run_sync(_run)
            await conn.commit()
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline (SQL script) mode is not supported; run against a database.")

connection = config.attributes.get("connection")
if connection is not None:
    _run(connection)
else:
    asyncio.run(_main())
