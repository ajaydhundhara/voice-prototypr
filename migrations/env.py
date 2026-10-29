"""Alembic environment: migrations run as the owner role, never as the application role."""

from alembic import context
from sqlalchemy import create_engine, pool

import crm.models  # noqa: F401  (registers every table on Base.metadata)
from crm.db import Base, async_url
from crm.settings import Settings

config = context.config


def database_url() -> str:
    url = config.get_main_option("sqlalchemy.url")
    if not url:
        url = Settings().require_migrations().migration_database_url
    return async_url(url)


def run() -> None:
    engine = create_engine(database_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    raise SystemExit("offline migrations are not supported; run against the database")
run()
