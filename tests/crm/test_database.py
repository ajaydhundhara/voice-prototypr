"""Tasks 1.2 and 1.3: roles, migrations, the test-database guard, and workspace isolation."""

import re
from pathlib import Path

import psycopg
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine

import crm.models  # noqa: F401
from crm.db import Base, async_url, libpq_url
from crm.testing import NotATestDatabase, empty, guard

SCHEMA = Path(__file__).resolve().parents[2] / "docs/specs/crm-schema.md"


def owner(crm) -> str:
    return libpq_url(crm.settings.migration_database_url)


def app_role(crm) -> str:
    return libpq_url(crm.settings.database_url)


async def test_the_migrations_build_what_the_models_describe(crm):
    engine = create_engine(async_url(crm.settings.migration_database_url))
    with engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    engine.dispose()
    # The unique (tenant_id, id) every business table gets for composite foreign keys is a
    # migration helper's work, not the models'.
    differences = [
        d
        for d in differences
        if not (d[0] == "remove_constraint" and d[1].name.endswith("_tenant_id_id"))
    ]
    assert differences == []


async def test_the_application_role_cannot_create_tables_or_turn_off_row_security(crm):
    with psycopg.connect(app_role(crm)) as connection:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("create table intruder (id int)")
        connection.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("alter table memberships disable row level security")
        connection.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("truncate audit_events")


def test_emptying_refuses_anything_but_a_test_database():
    with pytest.raises(NotATestDatabase):
        empty("postgresql://crm_owner@localhost/crm")
    with pytest.raises(NotATestDatabase):
        empty("postgresql://crm_owner@localhost/")

    class Development:
        def execute(self, sql):
            return self

        def fetchone(self):
            return ("crm",)

    # A URL that looks right is not enough: the server's own name is checked too.
    with pytest.raises(NotATestDatabase):
        guard("postgresql://crm_owner@localhost/crm_test", Development())


async def test_every_workspace_table_has_forced_row_security(crm):
    with psycopg.connect(owner(crm)) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "select table_name from information_schema.columns"
                " where table_schema = 'public' and column_name = 'tenant_id'"
            )
        }
        tables -= {"sessions"}  # looked up by token before a workspace is known
        tables |= {"tenants"}  # isolated by its own id
        unprotected = []
        for table in sorted(tables):
            secured = connection.execute(
                "select relrowsecurity and relforcerowsecurity from pg_class where relname = %s",
                (table,),
            ).fetchone()[0]
            policies = connection.execute(
                "select count(*) from pg_policies where tablename = %s"
                " and qual is not null and with_check is not null",
                (table,),
            ).fetchone()[0]
            if not (secured and policies):
                unprotected.append(table)
    assert tables >= {"memberships", "audit_events", "events", "jobs", "files"}
    assert unprotected == []


def append_only_tables() -> dict[str, str]:
    """Tables the schema marks append-only, with whatever qualifies the mark."""
    marked = {}
    for line in SCHEMA.read_text().splitlines():
        match = re.match(r"^([a-z_]+)\s{2,}.*\bappend-only\b(.*)$", line)
        if match:
            marked[match.group(1)] = match.group(2).strip()
    return marked


async def test_append_only_tables_cannot_be_changed_by_the_application(crm):
    marked = append_only_tables()
    assert {"audit_events", "events"} <= set(marked)
    with psycopg.connect(owner(crm)) as connection:
        existing = {
            row[0]
            for row in connection.execute(
                "select tablename from pg_tables where schemaname = 'public'"
            )
        }
        problems = []
        for table, qualifier in marked.items():
            if table not in existing or qualifier.startswith("once"):
                continue  # not built yet, or guarded by a trigger in a later phase
            for right in ("DELETE",) if qualifier else ("UPDATE", "DELETE"):
                allowed = connection.execute(
                    "select has_table_privilege('crm_app', %s, %s)", (table, right)
                ).fetchone()[0]
                if allowed:
                    problems.append(f"{table}: {right}")
    assert problems == []


async def test_plain_sql_sees_only_the_current_workspace(crm, a, b):
    with psycopg.connect(app_role(crm)) as connection:
        assert connection.execute("select count(*) from memberships").fetchone()[0] == 0
        connection.execute("select set_config('app.tenant_id', %s, false)", (a.id,))
        tenants = [str(r[0]) for r in connection.execute("select id from tenants")]
        members = connection.execute("select distinct tenant_id from memberships").fetchall()
        assert tenants == [a.id]
        assert [str(r[0]) for r in members] == [a.id]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute(
                "insert into memberships (id, tenant_id, user_id, roles, status)"
                " values (gen_random_uuid(), %s, %s, array['admin'], 'active')",
                (b.id, a.user_id("admin")),
            )
