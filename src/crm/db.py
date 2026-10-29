"""The database: the engine, sessions, the workspace setting, and the model base.

Every query runs as the application role inside a transaction that names its workspace with
`set_tenant`; row-level security hides every other workspace's rows.
"""

import asyncio
import uuid

from sqlalchemy import MetaData, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine as _create_async_engine
from sqlalchemy.orm import DeclarativeBase

from .settings import Settings

APP_ROLE = "crm_app"
DEFINER_ROLE = "crm_definer"

NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def async_url(url: str) -> str:
    """The same database URL, with the psycopg driver SQLAlchemy needs."""
    scheme, sep, rest = url.partition("://")
    if scheme in {"postgresql", "postgres"}:
        scheme = "postgresql+psycopg"
    return scheme + sep + rest


def libpq_url(url: str) -> str:
    """The same database URL, as psycopg itself takes it."""
    scheme, sep, rest = url.partition("://")
    return "postgresql" + sep + rest if scheme.startswith("postgres") else url


def create_engine(settings: Settings, url: str | None = None) -> AsyncEngine:
    return _create_async_engine(
        async_url(url or settings.database_url),
        pool_pre_ping=True,
        connect_args={"connect_timeout": settings.database_connect_timeout_s},
    )


def sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def set_tenant(session: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Name the workspace for the rest of this transaction; row-level security reads it."""
    await session.execute(
        text("select set_config('app.tenant_id', :tenant, true)"), {"tenant": str(tenant_id)}
    )


async def reachable(engine: AsyncEngine, timeout_s: float) -> bool:
    try:
        async with asyncio.timeout(timeout_s):
            async with engine.connect() as connection:
                await connection.execute(text("select 1"))
        return True
    except (SQLAlchemyError, OSError, TimeoutError):
        return False
