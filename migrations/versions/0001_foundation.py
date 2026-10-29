"""Foundation: identity, audit, the event history, jobs, idempotency keys and files.

Revision ID: 0001
Revises:
Created: 2026-10-26

Phase 1 of docs/specs/crm-build-plan.md. Every business table is isolated by workspace with
forced row-level security; history tables are append-only for the application role.

Five lookups must work before any workspace is named, or across all of them: signing in,
redeeming a one-time link, finding a workspace by slug, and leasing and failing jobs. Each is a
narrow SECURITY DEFINER function owned by `crm_definer`, a role that cannot sign in and that
alone may bypass row security. Nothing else in the application crosses workspaces.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

from crm.db import APP_ROLE, DEFINER_ROLE
from crm.platform.migration import grant_app, isolate, tenant_table

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TZ = sa.DateTime(timezone=True)


def keyed(table: str) -> list:
    return [
        sa.Column("id", sa.Uuid, nullable=False),
        sa.Column("created_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name=f"pk_{table}"),
    ]


def edited() -> list:
    return [
        sa.Column("updated_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("revision", sa.Integer, nullable=False, server_default="1"),
    ]


def in_tenant(table: str) -> list:
    return [
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=f"fk_{table}_tenant_id_tenants"
        ),
    ]


def tenant_index(table: str) -> None:
    op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])


DEFINER_FUNCTIONS = {
    "crm_login_memberships(uuid)": """
        create function crm_login_memberships(p_user uuid)
        returns table(tenant_id uuid, slug text, name text, roles text[], status text)
        language sql stable security definer set search_path = public, pg_temp as $$
            select m.tenant_id, t.slug, t.name, m.roles, m.status
            from memberships m join tenants t on t.id = m.tenant_id
            where m.user_id = p_user and t.status = 'active'
        $$""",
    "crm_user_token(text)": """
        create function crm_user_token(p_token_hash text)
        returns table(id uuid, tenant_id uuid, user_id uuid, purpose text,
                      expires_at timestamptz, used_at timestamptz)
        language sql stable security definer set search_path = public, pg_temp as $$
            select u.id, u.tenant_id, u.user_id, u.purpose, u.expires_at, u.used_at
            from user_tokens u where u.token_hash = p_token_hash
        $$""",
    "crm_tenant_id_by_slug(text)": """
        create function crm_tenant_id_by_slug(p_slug text) returns uuid
        language sql stable security definer set search_path = public, pg_temp as $$
            select t.id from tenants t where t.slug = p_slug
        $$""",
    "crm_lease_jobs(text, timestamptz, integer, integer)": """
        create function crm_lease_jobs(p_worker text, p_now timestamptz,
                                       p_lease_seconds integer, p_limit integer)
        returns table(id uuid, tenant_id uuid, topic text, payload jsonb,
                      attempts integer, max_attempts integer)
        language sql volatile security definer set search_path = public, pg_temp as $$
            with due as (
                select j.id from jobs j
                where j.done_at is null and j.failed_at is null
                  and j.attempts < j.max_attempts and j.available_at <= p_now
                  and (j.lease_expires_at is null or j.lease_expires_at <= p_now)
                order by j.available_at, j.id
                for update skip locked
                limit p_limit
            )
            update jobs j
            set leased_by = p_worker,
                lease_expires_at = p_now + make_interval(secs => p_lease_seconds),
                attempts = j.attempts + 1
            from due where j.id = due.id
            returning j.id, j.tenant_id, j.topic, j.payload, j.attempts, j.max_attempts
        $$""",
    "crm_fail_exhausted_jobs(timestamptz)": """
        create function crm_fail_exhausted_jobs(p_now timestamptz) returns integer
        language sql volatile security definer set search_path = public, pg_temp as $$
            with failed as (
                update jobs j
                set failed_at = p_now, leased_by = null, lease_expires_at = null,
                    last_error = coalesce(j.last_error, 'the lease expired on the last attempt')
                where j.done_at is null and j.failed_at is null
                  and j.attempts >= j.max_attempts
                  and j.lease_expires_at is not null and j.lease_expires_at <= p_now
                returning 1
            )
            select count(*)::integer from failed
        $$""",
}


def upgrade() -> None:
    op.execute("create extension if not exists citext")
    op.execute("create extension if not exists pg_trgm")
    op.execute(
        "create function crm_current_tenant() returns uuid language sql stable as"
        " $$ select nullif(current_setting('app.tenant_id', true), '')::uuid $$"
    )

    op.create_table(
        "tenants",
        *keyed("tenants"),
        *edited(),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("slug", sa.Text, nullable=False),
        sa.Column("timezone", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="active"),
        sa.Column("settings", pg.JSONB, nullable=False, server_default="{}"),
        sa.UniqueConstraint("slug", name="uq_tenants_slug"),
        sa.CheckConstraint("status in ('active', 'suspended')", name="ck_tenants_status"),
    )
    isolate("tenants", "id")
    grant_app("tenants", delete=False)

    op.create_table(
        "users",
        *keyed("users"),
        *edited(),
        sa.Column("email", pg.CITEXT, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("password_hash", sa.Text),
        sa.Column("status", sa.Text, nullable=False, server_default="active"),
        sa.Column("last_login_at", TZ),
        sa.UniqueConstraint("email", name="uq_users_email"),
        sa.CheckConstraint("status in ('active', 'disabled')", name="ck_users_status"),
    )
    grant_app("users", delete=False)  # not tied to one workspace; no row security

    op.create_table(
        "memberships",
        *keyed("memberships"),
        *edited(),
        *in_tenant("memberships"),
        sa.Column("user_id", sa.Uuid, nullable=False),
        sa.Column("roles", pg.ARRAY(sa.Text), nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_memberships_user_id_users"),
        sa.UniqueConstraint("tenant_id", "user_id", name="uq_memberships_tenant_id_user_id"),
        sa.CheckConstraint(
            "status in ('invited', 'active', 'removed')", name="ck_memberships_status"
        ),
        sa.CheckConstraint(
            "roles <@ array['admin', 'manager', 'salesperson', 'content_editor', 'approver']"
            " and cardinality(roles) > 0",
            name="ck_memberships_roles",
        ),
    )
    tenant_index("memberships")
    tenant_table("memberships")

    op.create_table(
        "sessions",
        *keyed("sessions"),
        sa.Column("user_id", sa.Uuid, nullable=False),
        sa.Column("tenant_id", sa.Uuid, nullable=False),
        sa.Column("token_hash", sa.Text, nullable=False),
        sa.Column("last_seen_at", TZ, nullable=False),
        sa.Column("expires_at", TZ, nullable=False),
        sa.Column("revoked_at", TZ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_sessions_user_id_users"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_sessions_tenant_id_tenants"
        ),
        sa.UniqueConstraint("token_hash", name="uq_sessions_token_hash"),
    )
    op.create_index("ix_sessions_user_id", "sessions", ["user_id"])
    grant_app("sessions", delete=False)  # looked up by token before a workspace is known

    op.create_table(
        "api_tokens",
        *keyed("api_tokens"),
        *in_tenant("api_tokens"),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("token_hash", sa.Text, nullable=False),
        sa.Column("scopes", pg.ARRAY(sa.Text), nullable=False, server_default="{}"),
        sa.Column("created_by", sa.Uuid, nullable=False),
        sa.Column("expires_at", TZ),
        sa.Column("revoked_at", TZ),
        sa.Column("last_used_at", TZ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name="fk_api_tokens_created_by_users"
        ),
        sa.UniqueConstraint("token_hash", name="uq_api_tokens_token_hash"),
    )
    tenant_index("api_tokens")
    tenant_table("api_tokens")

    op.create_table(
        "user_tokens",
        *keyed("user_tokens"),
        *in_tenant("user_tokens"),
        sa.Column("user_id", sa.Uuid, nullable=False),
        sa.Column("purpose", sa.Text, nullable=False),
        sa.Column("token_hash", sa.Text, nullable=False),
        sa.Column("expires_at", TZ, nullable=False),
        sa.Column("used_at", TZ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_user_tokens_user_id_users"),
        sa.UniqueConstraint("token_hash", name="uq_user_tokens_token_hash"),
        sa.CheckConstraint(
            "purpose in ('invitation', 'password_reset')", name="ck_user_tokens_purpose"
        ),
    )
    tenant_index("user_tokens")
    tenant_table("user_tokens")

    op.create_table(
        "audit_events",
        *keyed("audit_events"),
        *in_tenant("audit_events"),
        sa.Column("occurred_at", TZ, nullable=False),
        sa.Column("actor_type", sa.Text, nullable=False),
        sa.Column("actor_id", sa.Uuid),
        sa.Column("action", sa.Text, nullable=False),
        sa.Column("entity_type", sa.Text, nullable=False),
        sa.Column("entity_id", sa.Uuid),
        sa.Column("before", pg.JSONB),
        sa.Column("after", pg.JSONB),
        sa.Column("request_id", sa.Text),
        sa.CheckConstraint(
            "actor_type in ('user', 'ai', 'automation', 'system')",
            name="ck_audit_events_actor_type",
        ),
    )
    tenant_index("audit_events")
    tenant_table("audit_events", append_only=True)

    op.create_table(
        "events",
        *keyed("events"),
        *in_tenant("events"),
        sa.Column("position", sa.BigInteger, sa.Identity(always=True), nullable=False),
        sa.Column("contact_id", sa.Uuid),
        sa.Column("opportunity_id", sa.Uuid),
        sa.Column("conversation_id", sa.Uuid),
        sa.Column("occurred_at", TZ, nullable=False),
        sa.Column("actor_type", sa.Text, nullable=False),
        sa.Column("actor_id", sa.Uuid),
        sa.Column("type", sa.Text, nullable=False),
        sa.Column("source_type", sa.Text),
        sa.Column("source_id", sa.Uuid),
        sa.Column("payload", pg.JSONB, nullable=False, server_default="{}"),
        sa.Column("simulated", sa.Boolean, nullable=False, server_default="false"),
        sa.UniqueConstraint("position", name="uq_events_position"),
        sa.CheckConstraint(
            "actor_type in ('customer', 'user', 'ai', 'system', 'transport')",
            name="ck_events_actor_type",
        ),
    )
    tenant_index("events")
    op.create_index("ix_events_tenant_id_position", "events", ["tenant_id", "position"])
    tenant_table("events", append_only=True)

    op.create_table(
        "jobs",
        *keyed("jobs"),
        *in_tenant("jobs"),
        sa.Column("topic", sa.Text, nullable=False),
        sa.Column("payload", pg.JSONB, nullable=False, server_default="{}"),
        sa.Column("dedupe_key", sa.Text),
        sa.Column("available_at", TZ, nullable=False),
        sa.Column("leased_by", sa.Text),
        sa.Column("lease_expires_at", TZ),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer, nullable=False, server_default="5"),
        sa.Column("last_error", sa.Text),
        sa.Column("done_at", TZ),
        sa.Column("failed_at", TZ),
    )
    tenant_index("jobs")
    op.create_index(
        "ix_jobs_due",
        "jobs",
        ["available_at"],
        postgresql_where=sa.text("done_at is null and failed_at is null"),
    )
    op.create_index(
        "uq_jobs_pending_dedupe",
        "jobs",
        ["tenant_id", "topic", "dedupe_key"],
        unique=True,
        postgresql_where=sa.text(
            "dedupe_key is not null and done_at is null and failed_at is null"
        ),
    )
    tenant_table("jobs")

    op.create_table(
        "idempotency_keys",
        *keyed("idempotency_keys"),
        *in_tenant("idempotency_keys"),
        sa.Column("key", sa.Text, nullable=False),
        sa.Column("actor_type", sa.Text, nullable=False),
        sa.Column("actor_id", sa.Uuid, nullable=False),
        sa.Column("method", sa.Text, nullable=False),
        sa.Column("path", sa.Text, nullable=False),
        sa.Column("request_hash", sa.Text, nullable=False),
        sa.Column("response_status", sa.Integer),
        sa.Column("response_body", pg.JSONB),
        sa.Column("completed_at", TZ),
        sa.Column("expires_at", TZ, nullable=False),
        sa.UniqueConstraint(
            "tenant_id", "actor_id", "key", name="uq_idempotency_keys_tenant_id_actor_id_key"
        ),
    )
    tenant_index("idempotency_keys")
    tenant_table("idempotency_keys")

    op.create_table(
        "files",
        *keyed("files"),
        *in_tenant("files"),
        sa.Column("storage_key", sa.Text, nullable=False),
        sa.Column("original_name", sa.Text, nullable=False),
        sa.Column("content_type", sa.Text, nullable=False),
        sa.Column("size_bytes", sa.BigInteger, nullable=False),
        sa.Column("sha256", sa.Text, nullable=False),
        sa.Column("purpose", sa.Text, nullable=False),
        sa.Column("created_by", sa.Uuid, nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], name="fk_files_created_by_users"),
    )
    tenant_index("files")
    tenant_table("files", delete=False)

    for signature, body in DEFINER_FUNCTIONS.items():
        op.execute(body)
        op.execute(f"alter function {signature} owner to {DEFINER_ROLE}")
        op.execute(f"revoke all on function {signature} from public")
        op.execute(f"grant execute on function {signature} to {APP_ROLE}")
    op.execute(f"grant select on tenants, memberships, user_tokens to {DEFINER_ROLE}")
    op.execute(f"grant select, update on jobs to {DEFINER_ROLE}")


def downgrade() -> None:
    for signature in DEFINER_FUNCTIONS:
        op.execute(f"drop function if exists {signature}")
    for table in (
        "files",
        "idempotency_keys",
        "jobs",
        "events",
        "audit_events",
        "user_tokens",
        "api_tokens",
        "sessions",
        "memberships",
        "users",
        "tenants",
    ):
        op.drop_table(table)
    op.execute("drop function if exists crm_current_tenant()")
