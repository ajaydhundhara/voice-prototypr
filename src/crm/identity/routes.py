"""Sign-in, the signed-in member, the team, the workspace and its audit trail (task 1.5).

Routes are under `/v1`; who may call each is in docs/specs/crm-api.md.
"""

import uuid
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import func, select, text, update

from ..platform.context import CrmRoute, Ctx, access
from ..platform.errors import ApiError, check_revision, forbidden, invalid, not_found
from ..platform.models import AuditEvent
from ..platform.pagination import DEFAULT_LIMIT, MAX_LIMIT, keyset, page
from ..platform.stream import loader
from .models import ROLES, Membership, Session, Tenant, User, UserToken
from .passwords import MAX_LENGTH, MIN_LENGTH, hash_password, verify_password
from .sessions import (
    clear_cookie,
    create_session,
    hash_token,
    new_token,
    revoke_user_sessions,
    set_cookie,
)
from .workspaces import TenantSettings, check_timezone, find_or_create_user

router = APIRouter(route_class=CrmRoute)

INVITATION_DAYS, RESET_HOURS = 7, 24
EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
Password = Field(min_length=MIN_LENGTH, max_length=MAX_LENGTH)


def roles_field(roles: list[str]) -> list[str]:
    if not roles or set(roles) - set(ROLES):
        raise ValueError(f"roles must be one or more of {', '.join(ROLES)}")
    return sorted(set(roles))


# Records as the API returns them.


def member_record(user: User, membership: Membership) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "roles": sorted(membership.roles),
        "status": membership.status,
        "revision": membership.revision,
        "created_at": membership.created_at,
        "updated_at": membership.updated_at,
    }


def tenant_record(tenant: Tenant) -> dict:
    return {
        "id": tenant.id,
        "name": tenant.name,
        "slug": tenant.slug,
        "timezone": tenant.timezone,
        "status": tenant.status,
        "settings": tenant.settings,
        "revision": tenant.revision,
        "updated_at": tenant.updated_at,
    }


@loader("tenant")
async def load_tenant(db, tenant_id: uuid.UUID) -> dict | None:
    tenant = await db.get(Tenant, tenant_id)
    return tenant_record(tenant) if tenant else None


@loader("membership")
async def load_membership(db, membership_id: uuid.UUID) -> dict | None:
    row = (
        await db.execute(
            select(User, Membership)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.id == membership_id)
        )
    ).first()
    return member_record(*row) if row else None


async def me_record(ctx) -> dict:
    user = await ctx.db.get(User, ctx.user_id)
    tenant = await ctx.db.get(Tenant, ctx.tenant_id)
    return {
        "user": {"id": user.id, "email": user.email, "name": user.name},
        "workspace": {
            "id": tenant.id,
            "name": tenant.name,
            "slug": tenant.slug,
            "timezone": tenant.timezone,
        },
        "roles": sorted(ctx.roles),
        "settings": tenant.settings,
    }


async def membership_of(ctx, user_id: uuid.UUID) -> tuple[User, Membership]:
    row = (
        await ctx.db.execute(
            select(User, Membership)
            .join(Membership, Membership.user_id == User.id)
            .where(User.id == user_id)
        )
    ).first()
    if row is None:
        raise not_found("member")
    return row


async def one_time_link(ctx, user_id: uuid.UUID, purpose: str, lifetime: timedelta, path: str):
    token = new_token()
    expires_at = ctx.now() + lifetime
    ctx.db.add(
        UserToken(
            id=uuid.uuid4(),
            created_at=ctx.now(),
            tenant_id=ctx.tenant_id,
            user_id=user_id,
            purpose=purpose,
            token_hash=hash_token(token),
            expires_at=expires_at,
        )
    )
    await ctx.db.flush()
    # The token travels in the fragment, so it never reaches a server log.
    return {
        "token": token,
        "link": f"{ctx.settings.web_origin}{path}#token={token}",
        "expires_at": expires_at,
    }


async def redeem(ctx, token: str, purpose: str):
    """The one-time link behind a token, found before any workspace is named."""
    row = (
        await ctx.db.execute(
            text(
                "select id, tenant_id, user_id, purpose, expires_at, used_at"
                " from crm_user_token(:hash)"
            ),
            {"hash": hash_token(token)},
        )
    ).first()
    if row is None or row.purpose != purpose or row.used_at or row.expires_at <= ctx.now():
        raise forbidden("the link is not valid, has been used, or has expired")
    await ctx.use_tenant(row.tenant_id)
    await ctx.db.execute(update(UserToken).where(UserToken.id == row.id).values(used_at=ctx.now()))
    return row


async def sign_in(ctx, response: Response, user: User, roles: list[str]) -> dict:
    token, session = await create_session(ctx.db, ctx.settings, user.id, ctx.tenant_id, ctx.now())
    user.last_login_at = ctx.now()
    ctx.user_id, ctx.session_id, ctx.roles = user.id, session.id, frozenset(roles)
    set_cookie(response, ctx.settings, token)
    await ctx.audit("session.created", "session", session.id)
    return await me_record(ctx)


# Sign-in.


class Login(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=MAX_LENGTH)
    workspace: str | None = Field(None, max_length=100)


@router.post("/auth/login")
@access(public=True)
async def login(body: Login, ctx: Ctx, response: Response):
    user = (await ctx.db.execute(select(User).where(User.email == body.email))).scalar_one_or_none()
    hashed = user.password_hash if user else None
    if not await verify_password(ctx.settings.password_hashing, hashed, body.password) or (
        user.status != "active"
    ):
        raise ApiError("UNAUTHENTICATED", "the email or password is wrong")
    memberships = [
        row
        for row in (
            await ctx.db.execute(
                text("select tenant_id, slug, name, roles, status from crm_login_memberships(:u)"),
                {"u": user.id},
            )
        ).all()
        if row.status == "active"
    ]
    if body.workspace:
        chosen = [row for row in memberships if row.slug == body.workspace]
    else:
        chosen = memberships
    if not chosen:
        raise ApiError("UNAUTHENTICATED", "you are not a member of that workspace")
    if len(chosen) > 1:
        raise ApiError(
            "VALIDATION_FAILED",
            "you belong to several workspaces; name one",
            details=[
                {
                    "field": "workspace",
                    "problem": "choose one",
                    "choices": sorted(row.slug for row in chosen),
                }
            ],
        )
    await ctx.use_tenant(chosen[0].tenant_id)
    return await sign_in(ctx, response, user, chosen[0].roles)


@router.post("/auth/logout")
@access("member")
async def logout(ctx: Ctx, response: Response):
    await ctx.db.execute(
        update(Session).where(Session.id == ctx.session_id).values(revoked_at=ctx.now())
    )
    await ctx.audit("session.revoked", "session", ctx.session_id)
    clear_cookie(response)
    return {"status": "signed_out"}


class AcceptInvitation(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(max_length=MAX_LENGTH)
    name: str | None = Field(None, min_length=1, max_length=200)


@router.post("/auth/invitations/accept")
@access(public=True)
async def accept_invitation(body: AcceptInvitation, ctx: Ctx, response: Response):
    link = await redeem(ctx, body.token, "invitation")
    user, membership = await membership_of(ctx, link.user_id)
    if membership.status != "invited":
        raise forbidden("the invitation is no longer open")
    if user.password_hash:
        # An existing user proves who they are with their current password.
        if not await verify_password(
            ctx.settings.password_hashing, user.password_hash, body.password
        ):
            raise ApiError("UNAUTHENTICATED", "the password is wrong")
    else:
        if not MIN_LENGTH <= len(body.password) <= MAX_LENGTH:
            raise invalid("password", f"at least {MIN_LENGTH} characters")
        user.password_hash = await hash_password(ctx.settings.password_hashing, body.password)
    if body.name:
        user.name = body.name
    user.updated_at = ctx.now()
    before = {"status": membership.status}
    membership.status, membership.revision, membership.updated_at = (
        "active",
        membership.revision + 1,
        ctx.now(),
    )
    ctx.user_id = user.id
    await ctx.audit(
        "membership.activated", "membership", membership.id, before, {"status": "active"}
    )
    await ctx.emit("membership.updated", "membership", membership.id)
    return await sign_in(ctx, response, user, membership.roles)


class ResetRequest(BaseModel):
    email: str = Field(max_length=320)


@router.post("/auth/password-reset/request", status_code=202)
@access(public=True)
async def request_password_reset(body: ResetRequest, ctx: Ctx):
    """Always accepted. Until the backend can send email, nothing is sent: an admin creates a
    reset link with POST /users/{id}/password-reset and passes it on."""
    return {"status": "accepted"}


class ResetConfirm(BaseModel):
    token: str = Field(max_length=200)
    password: str = Password


@router.post("/auth/password-reset/confirm")
@access(public=True)
async def confirm_password_reset(body: ResetConfirm, ctx: Ctx):
    link = await redeem(ctx, body.token, "password_reset")
    user = await ctx.db.get(User, link.user_id)
    user.password_hash = await hash_password(ctx.settings.password_hashing, body.password)
    user.updated_at = ctx.now()
    await revoke_user_sessions(ctx.db, user.id, ctx.now())
    ctx.user_id = user.id
    await ctx.audit("user.password_reset", "user", user.id)
    return {"status": "password_changed"}


# The signed-in member.


@router.get("/me")
@access("member")
async def me(ctx: Ctx):
    return await me_record(ctx)


class PasswordChange(BaseModel):
    current_password: str = Field(max_length=MAX_LENGTH)
    new_password: str = Password


@router.post("/me/password")
@access("member")
async def change_password(body: PasswordChange, ctx: Ctx):
    user = await ctx.db.get(User, ctx.user_id)
    if not await verify_password(
        ctx.settings.password_hashing, user.password_hash, body.current_password
    ):
        raise ApiError("UNAUTHENTICATED", "the current password is wrong")
    user.password_hash = await hash_password(ctx.settings.password_hashing, body.new_password)
    user.updated_at = ctx.now()
    await revoke_user_sessions(ctx.db, user.id, ctx.now(), keep=ctx.session_id)
    await ctx.audit("user.password_changed", "user", user.id)
    return {"status": "password_changed"}


# The team.


@router.get("/users")
@access("member")
async def list_users(
    ctx: Ctx,
    status: Literal["invited", "active", "removed"] | None = None,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    cursor: str | None = None,
):
    stmt = select(User, Membership).join(Membership, Membership.user_id == User.id)
    if status:
        stmt = stmt.where(Membership.status == status)
    keys = [(User.name, str), (Membership.id, uuid.UUID)]
    stmt = keyset(stmt, keys, descending=False, cursor=cursor).limit(limit + 1)
    rows = (await ctx.db.execute(stmt)).all()
    return page(rows, limit, lambda row: [row[0].name, row[1].id], lambda r: member_record(*r))


class Invite(BaseModel):
    email: str = Field(max_length=320, pattern=EMAIL)
    name: str = Field(min_length=1, max_length=200)
    roles: list[str]

    @field_validator("roles")
    @classmethod
    def known_roles(cls, roles: list[str]) -> list[str]:
        return roles_field(roles)


@router.post("/users", status_code=201)
@access("admin")
async def invite(body: Invite, ctx: Ctx):
    user = await find_or_create_user(ctx.db, body.email, body.name, ctx.now())
    membership = (
        await ctx.db.execute(select(Membership).where(Membership.user_id == user.id))
    ).scalar_one_or_none()
    if membership and membership.status != "removed":
        raise invalid("email", "this person is already a member or invited")
    if membership is None:
        membership = Membership(
            id=uuid.uuid4(),
            created_at=ctx.now(),
            updated_at=ctx.now(),
            tenant_id=ctx.tenant_id,
            user_id=user.id,
            roles=body.roles,
            status="invited",
        )
        ctx.db.add(membership)
    else:
        membership.roles, membership.status = body.roles, "invited"
        membership.revision, membership.updated_at = membership.revision + 1, ctx.now()
    await ctx.db.flush()
    link = await one_time_link(
        ctx, user.id, "invitation", timedelta(days=INVITATION_DAYS), "/invitation"
    )
    await ctx.audit(
        "membership.invited",
        "membership",
        membership.id,
        after={"user_id": user.id, "roles": body.roles},
    )
    await ctx.emit("membership.updated", "membership", membership.id)
    return {"user": member_record(user, membership), "secret": {"invitation": link}}


class MemberChange(BaseModel):
    expected_revision: int
    roles: list[str] | None = None
    status: Literal["active", "removed"] | None = None

    @field_validator("roles")
    @classmethod
    def known_roles(cls, roles: list[str] | None) -> list[str] | None:
        return None if roles is None else roles_field(roles)


@router.patch("/users/{user_id}")
@access("admin")
async def change_member(user_id: uuid.UUID, body: MemberChange, ctx: Ctx):
    user, membership = await membership_of(ctx, user_id)
    check_revision(membership.revision, body.expected_revision)
    before = member_record(user, membership)
    roles = body.roles if body.roles is not None else list(membership.roles)
    status = body.status or membership.status
    if status == "active" and membership.status == "invited":
        raise invalid("status", "an invited person becomes active by accepting the invitation")
    if status == "active" and not user.password_hash:
        raise invalid("status", "this person has never set a password; invite them again")
    was_admin = membership.status == "active" and "admin" in membership.roles
    stays_admin = status == "active" and "admin" in roles
    if was_admin and not stays_admin:
        others = (
            await ctx.db.execute(
                select(func.count())
                .select_from(Membership)
                .where(
                    Membership.status == "active",
                    Membership.roles.contains(["admin"]),
                    Membership.id != membership.id,
                )
            )
        ).scalar_one()
        if others == 0:
            raise ApiError(
                "POLICY_BLOCKED",
                "the last admin cannot be removed",
                details={"check": "last_admin"},
            )
    membership.roles, membership.status = roles, status
    membership.revision, membership.updated_at = membership.revision + 1, ctx.now()
    if status == "removed":
        await revoke_user_sessions(ctx.db, user.id, ctx.now(), tenant_id=ctx.tenant_id)
    after = member_record(user, membership)
    await ctx.audit("membership.changed", "membership", membership.id, before, after)
    await ctx.emit("membership.updated", "membership", membership.id)
    return after


@router.post("/users/{user_id}/password-reset", status_code=201)
@access("admin")
async def create_reset_link(user_id: uuid.UUID, ctx: Ctx):
    user, membership = await membership_of(ctx, user_id)
    if membership.status == "removed":
        raise not_found("member")
    link = await one_time_link(
        ctx, user.id, "password_reset", timedelta(hours=RESET_HOURS), "/password-reset"
    )
    await ctx.audit("user.password_reset_link_created", "user", user.id)
    return {"user_id": user.id, "secret": {"password_reset": link}}


# The workspace.


@router.get("/tenants/current")
@access("member")
async def current_tenant(ctx: Ctx):
    return tenant_record(await ctx.db.get(Tenant, ctx.tenant_id))


class TenantChange(BaseModel):
    expected_revision: int
    name: str | None = Field(None, min_length=1, max_length=200)
    timezone: str | None = Field(None, max_length=64)
    settings: dict | None = None


@router.patch("/tenants/current")
@access("admin")
async def change_tenant(body: TenantChange, ctx: Ctx):
    tenant = await ctx.db.get(Tenant, ctx.tenant_id)
    check_revision(tenant.revision, body.expected_revision)
    before = tenant_record(tenant)
    if body.timezone is not None:
        try:
            tenant.timezone = check_timezone(body.timezone)
        except ValueError as error:
            raise invalid("timezone", str(error)) from error
    if body.name is not None:
        tenant.name = body.name
    if body.settings is not None:
        merged = TenantSettings.model_validate(tenant.settings).model_dump(mode="json")
        merged.update(body.settings)
        try:
            settings = TenantSettings.model_validate(merged)
        except ValidationError as error:
            raise ApiError(
                "VALIDATION_FAILED",
                "the settings are not valid",
                details=[
                    {"field": "settings." + ".".join(str(p) for p in e["loc"]), "problem": e["msg"]}
                    for e in error.errors()
                ],
            ) from error
        owner = settings.default_owner_user_id
        if owner is not None:
            member = (
                await ctx.db.execute(
                    select(Membership).where(
                        Membership.user_id == owner, Membership.status == "active"
                    )
                )
            ).scalar_one_or_none()
            if member is None:
                raise invalid("settings.default_owner_user_id", "not an active member")
        tenant.settings = settings.model_dump(mode="json")
    tenant.revision, tenant.updated_at = tenant.revision + 1, ctx.now()
    after = tenant_record(tenant)
    await ctx.audit("tenant.changed", "tenant", tenant.id, before, after)
    await ctx.emit("tenant.updated", "tenant", tenant.id)
    return after


@router.get("/audit-events")
@access("manager")
async def list_audit_events(
    ctx: Ctx,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    action: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    cursor: str | None = None,
):
    stmt = select(AuditEvent)
    for column, value in (
        (AuditEvent.entity_type, entity_type),
        (AuditEvent.entity_id, entity_id),
        (AuditEvent.actor_id, actor_id),
        (AuditEvent.action, action),
    ):
        if value is not None:
            stmt = stmt.where(column == value)
    if since:
        stmt = stmt.where(AuditEvent.occurred_at >= since)
    if until:
        stmt = stmt.where(AuditEvent.occurred_at < until)
    keys = [(AuditEvent.occurred_at, datetime.fromisoformat), (AuditEvent.id, uuid.UUID)]
    stmt = keyset(stmt, keys, descending=True, cursor=cursor).limit(limit + 1)
    rows = (await ctx.db.execute(stmt)).scalars().all()
    return page(
        rows,
        limit,
        lambda e: [e.occurred_at.isoformat(), e.id],
        lambda e: {
            "id": e.id,
            "occurred_at": e.occurred_at,
            "actor": {"type": e.actor_type, "id": e.actor_id},
            "action": e.action,
            "entity": {"type": e.entity_type, "id": e.entity_id},
            "before": e.before,
            "after": e.after,
            "request_id": e.request_id,
        },
    )
