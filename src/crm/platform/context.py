"""How every `/v1` request runs (tasks 1.3 to 1.6).

Each route declares who may call it with `@access(...)`; a route without a declaration fails at
startup. `CrmRoute` then wraps the endpoint:

1. Unknown query parameters are refused, so a misspelled filter never returns everything.
2. The request runs in one transaction. A signed-in request first names its workspace with
   `set_config('app.tenant_id', ...)`, so row-level security hides every other workspace.
3. The session cookie is checked and the member's roles compared with the declaration.
4. A write carries an `Idempotency-Key`; a repeat replays the first answer (idempotency.py).
5. A successful write must have written an audit row, or the request fails.

Streams authenticate in a short transaction and then run without one.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import Depends, Request
from fastapi.routing import APIRoute
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..clock import Clock
from ..db import set_tenant
from ..identity.models import Membership, Session
from ..identity.sessions import COOKIE, resolve
from ..settings import Settings
from . import idempotency
from .errors import ApiError, forbidden, unauthenticated
from .history import Actor, append_event, audit
from .jobs import enqueue

WRITES = {"POST", "PUT", "PATCH", "DELETE"}
TOUCH_AFTER = timedelta(minutes=1)

# The short role names the API spec uses, and the membership roles each one admits.
GROUPS = {
    "member": {"admin", "manager", "salesperson", "content_editor", "approver"},
    "manager": {"manager", "admin"},
    "editor": {"content_editor", "admin"},
    "approver": {"approver"},
    "admin": {"admin"},
}


@dataclass(frozen=True)
class Access:
    groups: frozenset[str] = frozenset()
    public: bool = False
    stream: bool = False

    def allows(self, roles: frozenset[str]) -> bool:
        return any(roles & GROUPS[group] for group in self.groups)


def access(*groups: str, public: bool = False, stream: bool = False) -> Callable:
    """Declare who may call a route: `@access("member")`, `@access("admin")`, or
    `@access(public=True)` for sign-in and signed links. Place it under the route decorator."""
    unknown = set(groups) - set(GROUPS)
    if unknown or (public and groups) or not (public or groups):
        raise ValueError(f"access needs known groups or public=True, not {groups!r}")

    def declare(endpoint: Callable) -> Callable:
        endpoint.crm_access = Access(frozenset(groups), public, stream)
        return endpoint

    return declare


@dataclass
class Context:
    """One request: its transaction, its workspace, who is asking, and how to record changes."""

    request: Request
    settings: Settings
    clock: Clock
    request_id: str
    session: AsyncSession | None = None
    tenant_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    session_id: uuid.UUID | None = None
    roles: frozenset[str] = frozenset()
    audits: int = 0
    _now: datetime | None = field(default=None, repr=False)

    def now(self) -> datetime:
        """One time for the whole request, from the clock."""
        if self._now is None:
            self._now = self.clock.now()
        return self._now

    @property
    def db(self) -> AsyncSession:
        if self.session is None:
            raise RuntimeError("this request has no transaction")
        return self.session

    @property
    def actor(self) -> Actor:
        return Actor("user", self.user_id) if self.user_id else Actor("system")

    def has(self, group: str) -> bool:
        return bool(self.roles & GROUPS[group])

    async def use_tenant(self, tenant_id: uuid.UUID) -> None:
        await set_tenant(self.db, tenant_id)
        self.tenant_id = tenant_id

    async def audit(self, action, entity_type, entity_id, before=None, after=None) -> None:
        if self.tenant_id is None:
            raise RuntimeError("an audit row needs a workspace")
        await audit(
            self.db,
            tenant_id=self.tenant_id,
            at=self.now(),
            actor=self.actor,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            before=before,
            after=after,
            request_id=self.request_id,
        )
        self.audits += 1

    async def emit(self, type, source_type=None, source_id=None, payload=None, **links) -> int:
        return await append_event(
            self.db,
            tenant_id=self.tenant_id,
            at=self.now(),
            actor=self.actor,
            type=type,
            source_type=source_type,
            source_id=source_id,
            payload=payload,
            **links,
        )

    async def enqueue(self, topic, payload, **options) -> uuid.UUID | None:
        return await enqueue(self.db, self.tenant_id, self.now(), topic, payload, **options)


def current(request: Request) -> Context:
    return request.state.ctx


Ctx = Annotated[Context, Depends(current)]


def query_names(dependant) -> set[str]:
    names = {param.alias for param in dependant.query_params}
    for child in dependant.dependencies:
        names |= query_names(child)
    return names


async def authenticate(ctx: Context, declared: Access) -> None:
    token = ctx.request.cookies.get(COOKIE)
    found = await resolve(ctx.db, token, ctx.now(), ctx.settings) if token else None
    if found is None:
        raise unauthenticated()
    session, user = found
    await ctx.use_tenant(session.tenant_id)
    membership = (
        await ctx.db.execute(
            select(Membership).where(Membership.user_id == user.id, Membership.status == "active")
        )
    ).scalar_one_or_none()
    if membership is None:
        raise unauthenticated()
    ctx.user_id, ctx.session_id = user.id, session.id
    ctx.roles = frozenset(membership.roles)
    if not declared.allows(ctx.roles):
        raise forbidden()
    if ctx.now() - session.last_seen_at > TOUCH_AFTER:
        await ctx.db.execute(
            update(Session).where(Session.id == session.id).values(last_seen_at=ctx.now())
        )


class CrmRoute(APIRoute):
    def get_route_handler(self):
        declared: Access | None = getattr(self.endpoint, "crm_access", None)
        if declared is None:
            raise RuntimeError(f"{self.path} does not declare who may call it (@access)")
        inner = super().get_route_handler()
        allowed = query_names(self.dependant)

        async def handler(request: Request):
            unknown = sorted(set(request.query_params) - allowed)
            if unknown:
                raise ApiError(
                    "VALIDATION_FAILED",
                    "unknown query parameter",
                    details=[{"field": name, "problem": "unknown parameter"} for name in unknown],
                )
            state = request.app.state
            ctx = Context(
                request=request,
                settings=state.settings,
                clock=state.clock,
                request_id=request.state.request_id,
            )
            request.state.ctx = ctx

            if declared.stream:
                async with state.sessions() as db, db.begin():
                    ctx.session = db
                    await authenticate(ctx, declared)
                ctx.session = None
                return await inner(request)

            async with state.sessions() as db:
                async with db.begin():
                    ctx.session = db
                    if not declared.public:
                        await authenticate(ctx, declared)
                    write = request.method in WRITES and not declared.public
                    key_id = None
                    if write:
                        key_id, replay = await idempotency.begin(ctx)
                        if replay is not None:
                            return replay
                    response = await inner(request)
                    if write and response.status_code < 400:
                        if ctx.audits == 0:
                            raise RuntimeError(f"{request.method} {self.path} wrote no audit row")
                        await idempotency.finish(ctx, key_id, response)
                    return response

        return handler
