"""The live stream, `GET /v1/stream` (task 1.9).

Every event is followed by a NOTIFY carrying its workspace and position. The API process keeps
one listening connection; for each notification it loads the event and the record it points
at, and passes them to the open streams of that workspace that may see it.

A browser reconnecting with `Last-Event-ID` gets what it missed, replayed from the event
history by position. If it is too far behind, it gets `resync` and reloads its screen. Live
events are subscribed to before the replay, and any already replayed are skipped.

An event's data is the record it points at as it is when the event is sent, so a replayed
event shows the record's current state, not its state at the time of the event.
"""

import asyncio
import contextlib
import json
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field

import psycopg
from fastapi import APIRouter, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..db import set_tenant
from .context import CrmRoute, Ctx, access
from .history import EVENTS_CHANNEL
from .models import Event

REPLAY_LIMIT = 500
QUEUE_SIZE = 1000
KEEPALIVE_S = 15.0

log = logging.getLogger("crm.stream")
router = APIRouter(route_class=CrmRoute)

Loader = Callable[[AsyncSession, uuid.UUID], Awaitable[dict | None]]
LOADERS: dict[str, Loader] = {}


def loader(source_type: str) -> Callable[[Loader], Loader]:
    """Register how to load the record an event of this source type points at."""

    def register(fn: Loader) -> Loader:
        LOADERS[source_type] = fn
        return fn

    return register


def visible(event_type: str, roles: frozenset[str]) -> bool:
    """Whether a member with these roles may see an event. Every member may read everything
    the foundation emits; later phases narrow this as private records appear."""
    return True


@dataclass(frozen=True)
class Message:
    position: int
    type: str
    data: dict

    def encode(self) -> str:
        data = json.dumps(jsonable_encoder(self.data), separators=(",", ":"))
        return f"id: {self.position}\nevent: {self.type}\ndata: {data}\n\n"


RESYNC = Message(0, "resync", {})


@dataclass(eq=False)
class Subscriber:
    tenant_id: uuid.UUID
    roles: frozenset[str]
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(QUEUE_SIZE))
    overflowed: bool = False


async def message_for(db: AsyncSession, event: Event) -> Message:
    record = None
    fetch = LOADERS.get(event.source_type or "")
    if fetch and event.source_id:
        record = await fetch(db, event.source_id)
    data = {
        "event_id": event.id,
        "occurred_at": event.occurred_at,
        "source": {"type": event.source_type, "id": event.source_id},
        "record": record,
        "payload": event.payload,
    }
    return Message(event.position, event.type, data)


class Hub:
    """The open streams of this process, by workspace."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]):
        self.sessions = sessions
        self.subscribers: dict[uuid.UUID, set[Subscriber]] = {}

    def subscribe(self, tenant_id: uuid.UUID, roles: frozenset[str]) -> Subscriber:
        subscriber = Subscriber(tenant_id, roles)
        self.subscribers.setdefault(tenant_id, set()).add(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: Subscriber) -> None:
        group = self.subscribers.get(subscriber.tenant_id, set())
        group.discard(subscriber)
        if not group:
            self.subscribers.pop(subscriber.tenant_id, None)

    async def dispatch(self, notification: str) -> None:
        """Pass one notified event, "<tenant id> <position>", to its workspace's streams."""
        try:
            tenant_text, position_text = notification.split()
            tenant_id, position = uuid.UUID(tenant_text), int(position_text)
        except ValueError:
            log.warning("ignored a malformed event notification")
            return
        group = self.subscribers.get(tenant_id)
        if not group:
            return
        async with self.sessions() as db, db.begin():
            await set_tenant(db, tenant_id)
            event = (
                await db.execute(select(Event).where(Event.position == position))
            ).scalar_one_or_none()
            if event is None:
                return
            message = await message_for(db, event)
        for subscriber in list(group):
            if not visible(message.type, subscriber.roles):
                continue
            try:
                subscriber.queue.put_nowait(message)
            except asyncio.QueueFull:
                subscriber.overflowed = True

    async def replay(self, tenant_id: uuid.UUID, after: int) -> list[Message] | None:
        """The events after a position, or None when there are too many to replay."""
        async with self.sessions() as db, db.begin():
            await set_tenant(db, tenant_id)
            events = (
                (
                    await db.execute(
                        select(Event)
                        .where(Event.position > after)
                        .order_by(Event.position)
                        .limit(REPLAY_LIMIT + 1)
                    )
                )
                .scalars()
                .all()
            )
            if len(events) > REPLAY_LIMIT:
                return None
            return [await message_for(db, event) for event in events]


async def listen(conninfo: str, hub: Hub, ready: asyncio.Event | None = None) -> None:
    """Feed the hub from database notifications until cancelled, reconnecting on failure."""
    while True:
        try:
            async with await psycopg.AsyncConnection.connect(conninfo, autocommit=True) as conn:
                await conn.execute(f"LISTEN {EVENTS_CHANNEL}")
                if ready is not None:
                    ready.set()
                async for notification in conn.notifies():
                    try:
                        await hub.dispatch(notification.payload)
                    except Exception:
                        log.exception("could not pass an event to the live streams")
        except (OSError, psycopg.Error):
            log.warning("live stream listener lost its connection; retrying")
            await asyncio.sleep(1)


def last_event_id(request: Request) -> int | None:
    value = request.headers.get("last-event-id")
    if value is None:
        return None
    try:
        return max(int(value), 0)
    except ValueError:
        return -1


async def events_for(
    request: Request,
    hub: Hub,
    tenant_id: uuid.UUID,
    roles: frozenset[str],
    keepalive_s: float = KEEPALIVE_S,
) -> AsyncIterator[str]:
    subscriber = hub.subscribe(tenant_id, roles)
    try:
        sent = 0
        after = last_event_id(request)
        if after is not None:
            missed = await hub.replay(tenant_id, after) if after >= 0 else None
            if missed is None:
                yield RESYNC.encode()
            else:
                for message in missed:
                    if visible(message.type, roles):
                        yield message.encode()
                    sent = message.position
        yield ": connected\n\n"
        while not await request.is_disconnected():
            if subscriber.overflowed:
                yield RESYNC.encode()
                return
            try:
                message = await asyncio.wait_for(subscriber.queue.get(), keepalive_s)
            except TimeoutError:
                yield ": keepalive\n\n"
                continue
            if message.position > sent:
                sent = message.position
                yield message.encode()
    finally:
        hub.unsubscribe(subscriber)


@router.get("/stream")
@access("member", stream=True)
async def stream(request: Request, ctx: Ctx):
    hub: Hub = request.app.state.hub
    return StreamingResponse(
        events_for(request, hub, ctx.tenant_id, ctx.roles),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


async def stop(task: asyncio.Task | None) -> None:
    if task is not None:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
