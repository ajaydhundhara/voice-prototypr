"""Creating workspaces and their members, and the settings a workspace keeps.

No route creates a workspace: `python -m crm.seed` and the test hook do, through
`create_workspace`.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import set_tenant
from ..platform.history import SYSTEM, audit
from .models import ROLES, Membership, Tenant, User
from .passwords import hash_password

Day = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contacts_per_day: int = Field(3, ge=1, le=50)
    call_attempts_per_day: int = Field(2, ge=1, le=20)
    hold_after_unanswered_calls: int = Field(3, ge=1, le=20)


class Hours(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: time = time(9, 0)
    end: time = time(20, 0)
    days: list[Day] = ["mon", "tue", "wed", "thu", "fri", "sat"]


class TenantSettings(BaseModel):
    """What `tenants.settings` holds. Unknown keys are refused."""

    model_config = ConfigDict(extra="forbid")
    default_owner_user_id: uuid.UUID | None = None
    limits: Limits = Limits()
    working_hours: Hours = Hours()
    calling_hours: Hours = Hours()
    holidays: list[date] = []
    calls_per_day: int | None = Field(None, ge=1, le=10000)
    dispatch_enabled: bool = True


def check_timezone(name: str) -> str:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise ValueError(f"unknown timezone {name!r}") from error
    return name


class NewMember(BaseModel):
    email: str
    name: str
    roles: list[str]
    password: str | None = None

    @field_validator("roles")
    @classmethod
    def known_roles(cls, roles: list[str]) -> list[str]:
        if not roles or set(roles) - set(ROLES):
            raise ValueError(f"roles must be some of {ROLES}")
        return roles


@dataclass(frozen=True)
class CreatedWorkspace:
    id: uuid.UUID
    users: dict[str, uuid.UUID]


async def tenant_id_by_slug(db: AsyncSession, slug: str) -> uuid.UUID | None:
    """Find a workspace by slug before any workspace is named (crm_tenant_id_by_slug)."""
    return (
        await db.execute(text("select crm_tenant_id_by_slug(:slug)"), {"slug": slug})
    ).scalar_one_or_none()


async def find_or_create_user(
    db: AsyncSession, email: str, name: str, now: datetime, password_hash: str | None = None
) -> User:
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is None:
        user = User(
            id=uuid.uuid4(),
            created_at=now,
            updated_at=now,
            email=email,
            name=name,
            password_hash=password_hash,
        )
        db.add(user)
        await db.flush()
    elif password_hash and not user.password_hash:
        user.password_hash = password_hash
    return user


async def create_workspace(
    db: AsyncSession,
    *,
    now: datetime,
    name: str,
    slug: str,
    timezone: str,
    members: list[NewMember],
    password_hashing: str,
) -> CreatedWorkspace:
    """Create a workspace with active members, in the caller's transaction."""
    check_timezone(timezone)
    tenant_id = uuid.uuid4()
    await set_tenant(db, tenant_id)
    db.add(
        Tenant(
            id=tenant_id,
            created_at=now,
            updated_at=now,
            name=name,
            slug=slug,
            timezone=timezone,
            settings=TenantSettings().model_dump(mode="json"),
        )
    )
    await db.flush()
    users = {}
    for member in members:
        hashed = await hash_password(password_hashing, member.password) if member.password else None
        user = await find_or_create_user(db, member.email, member.name, now, hashed)
        membership = Membership(
            id=uuid.uuid4(),
            created_at=now,
            updated_at=now,
            tenant_id=tenant_id,
            user_id=user.id,
            roles=member.roles,
            status="active",
        )
        db.add(membership)
        await db.flush()
        await audit(
            db,
            tenant_id=tenant_id,
            at=now,
            actor=SYSTEM,
            action="membership.created",
            entity_type="membership",
            entity_id=membership.id,
            after={"user_id": user.id, "roles": member.roles, "status": "active"},
        )
        users[member.email] = user.id
    await audit(
        db,
        tenant_id=tenant_id,
        at=now,
        actor=SYSTEM,
        action="tenant.created",
        entity_type="tenant",
        entity_id=tenant_id,
        after={"name": name, "slug": slug, "timezone": timezone},
    )
    return CreatedWorkspace(tenant_id, users)
