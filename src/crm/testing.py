"""What tests need from the backend, including the hook the first-journey tests open.

The hook's contract is written in tests/crm/journey/backend.py. Tests use a separate database,
`crm_test`, migrated once per run and emptied before each use. Emptying it refuses any database
whose name does not end in `_test`, checked both in the URL and on the server.
"""

import os
import shutil
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from urllib.parse import urlparse

import psycopg
from fastapi import FastAPI

from .api import create_app
from .clock import Clock, SystemClock
from .db import libpq_url
from .identity.workspaces import NewMember, create_workspace
from .platform.jobs import run_pending
from .settings import Settings

ROOT = Path(__file__).resolve().parents[2]
TEST_WEB_ORIGIN = "https://crm.test"
TEST_DATABASE_URL = "postgresql://crm_app@localhost/crm_test"
TEST_MIGRATION_DATABASE_URL = "postgresql://crm_owner@localhost/crm_test"
TEST_SIGNING_KEY = "test-signing-key-for-crm-tests-only-0123456789"


def settings_for_tests(**overrides) -> Settings:
    """Settings that never read `.env`, so a developer's configuration cannot leak in."""
    values = {
        "database_url": os.environ.get("CRM_TEST_DATABASE_URL", TEST_DATABASE_URL),
        "migration_database_url": os.environ.get(
            "CRM_TEST_MIGRATION_DATABASE_URL", TEST_MIGRATION_DATABASE_URL
        ),
        "web_origin": TEST_WEB_ORIGIN,
        "signing_key": TEST_SIGNING_KEY,
        "password_hashing": "fast",
        **overrides,
    }
    return Settings(_env_file=None, **values)


class NotATestDatabase(RuntimeError):
    pass


def guard(url: str, connection: psycopg.Connection | None = None) -> None:
    """Stop unless the database is a test database, by its URL and by the server's own name."""
    name = urlparse(libpq_url(url)).path.lstrip("/")
    if not name.endswith("_test"):
        raise NotATestDatabase(f"refusing to empty {name or 'the default database'!r}")
    if connection is not None:
        actual = connection.execute("select current_database()").fetchone()[0]
        if not actual.endswith("_test"):
            raise NotATestDatabase(f"refusing to empty {actual!r}")


@cache
def migrate(migration_url: str) -> None:
    """Bring a test database to the latest migration, once per process."""
    from alembic import command
    from alembic.config import Config

    guard(migration_url)
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", migration_url)
    command.upgrade(config, "head")


def empty(migration_url: str) -> None:
    """Empty every table of a test database, as the owner, after the guard."""
    guard(migration_url)
    with psycopg.connect(libpq_url(migration_url), autocommit=True) as connection:
        guard(migration_url, connection)
        tables = [
            row[0]
            for row in connection.execute(
                "select tablename from pg_tables where schemaname = 'public'"
                " and tablename <> 'alembic_version'"
            )
        ]
        if tables:
            connection.execute(
                "truncate " + ", ".join(f'"{t}"' for t in tables) + " restart identity cascade"
            )


def prepare(settings: Settings) -> None:
    migrate(settings.migration_database_url)
    empty(settings.migration_database_url)


@dataclass
class Backend:
    app: FastAPI
    settings: Settings
    clock: Clock
    fakes: dict = field(default_factory=dict)

    async def create_workspace(self, *, name, slug, timezone, members) -> dict:
        new = [
            NewMember(email=m.email, name=m.name, roles=list(m.roles), password=m.password)
            for m in members
        ]
        async with self.app.state.sessions() as db, db.begin():
            created = await create_workspace(
                db,
                now=self.clock.now(),
                name=name,
                slug=slug,
                timezone=timezone,
                members=new,
                password_hashing=self.settings.password_hashing,
            )
        return {"id": created.id, "users": created.users}

    async def run_pending_jobs(self) -> int:
        return await run_pending(self.app.state.sessions, self.clock, "test-worker")


@asynccontextmanager
async def backend(
    *, clock=None, dispatcher=None, whatsapp=None, model=None, worker_secret=None, **overrides
) -> AsyncIterator[Backend]:
    files_dir = tempfile.mkdtemp(prefix="crm-files-")
    try:
        settings = settings_for_tests(**{"files_dir": files_dir, **overrides})
        prepare(settings)
        clock = clock or SystemClock()
        app = create_app(settings, clock=clock)
        fakes = {
            "dispatcher": dispatcher,
            "whatsapp": whatsapp,
            "model": model,
            "worker_secret": worker_secret,
        }
        async with app.router.lifespan_context(app):
            yield Backend(app=app, settings=settings, clock=clock, fakes=fakes)
    finally:
        shutil.rmtree(files_dir, ignore_errors=True)
