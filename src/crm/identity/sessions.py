"""Sessions: the cookie, the stored hash of its value, and the checks that end a session.

A session ends when it is revoked, after `session_idle_hours` without use, or after
`session_max_days` in all. Only a SHA-256 hash of the cookie value is stored.
"""

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta

from fastapi import Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..settings import Settings
from .models import Session, User

COOKIE = "crm_session"


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def create_session(
    db: AsyncSession, settings: Settings, user_id: uuid.UUID, tenant_id: uuid.UUID, now: datetime
) -> tuple[str, Session]:
    token = new_token()
    session = Session(
        id=uuid.uuid4(),
        created_at=now,
        user_id=user_id,
        tenant_id=tenant_id,
        token_hash=hash_token(token),
        last_seen_at=now,
        expires_at=now + timedelta(days=settings.session_max_days),
    )
    db.add(session)
    await db.flush()
    return token, session


async def resolve(db: AsyncSession, token: str, now: datetime, settings: Settings):
    """The live session for a cookie value, with its user, or None."""
    row = (
        await db.execute(
            select(Session, User)
            .join(User, User.id == Session.user_id)
            .where(Session.token_hash == hash_token(token))
        )
    ).first()
    if row is None:
        return None
    session, user = row
    idle_limit = now - timedelta(hours=settings.session_idle_hours)
    if (
        session.revoked_at is not None
        or session.expires_at <= now
        or session.last_seen_at <= idle_limit
        or user.status != "active"
    ):
        return None
    return session, user


async def revoke_user_sessions(
    db: AsyncSession,
    user_id: uuid.UUID,
    now: datetime,
    *,
    tenant_id: uuid.UUID | None = None,
    keep: uuid.UUID | None = None,
) -> None:
    """End a user's sessions: all of them, or only those in one workspace, or all but one."""
    stmt = update(Session).where(Session.user_id == user_id, Session.revoked_at.is_(None))
    if tenant_id is not None:
        stmt = stmt.where(Session.tenant_id == tenant_id)
    if keep is not None:
        stmt = stmt.where(Session.id != keep)
    await db.execute(stmt.values(revoked_at=now))


def set_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=settings.session_max_days * 86400,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )


def clear_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE, httponly=True, secure=True, samesite="lax", path="/")
