"""Writing history: an audit row for every change, and events for the live stream.

Both are written in the transaction that makes the change, so they commit or vanish with it.
An event is followed by a NOTIFY carrying its workspace and position; the API process passes it
to open streams once the transaction commits.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from fastapi.encoders import jsonable_encoder
from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AuditEvent, Event

EVENTS_CHANNEL = "crm_events"


@dataclass(frozen=True)
class Actor:
    type: str  # user, ai, automation, system (and customer or transport for events)
    id: uuid.UUID | None = None


SYSTEM = Actor("system")


def plain(value: object) -> object:
    """A value as JSON stores it: UUIDs and times become strings."""
    return jsonable_encoder(value) if value is not None else None


async def audit(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    at: datetime,
    actor: Actor,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
    before: object = None,
    after: object = None,
    request_id: str | None = None,
) -> None:
    await session.execute(
        insert(AuditEvent).values(
            tenant_id=tenant_id,
            created_at=at,
            occurred_at=at,
            actor_type=actor.type,
            actor_id=actor.id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            before=plain(before),
            after=plain(after),
            request_id=request_id,
        )
    )


async def append_event(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    at: datetime,
    actor: Actor,
    type: str,
    source_type: str | None = None,
    source_id: uuid.UUID | None = None,
    payload: dict | None = None,
    contact_id: uuid.UUID | None = None,
    opportunity_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
    simulated: bool = False,
) -> int:
    """Append an event and announce it; returns its position."""
    position = (
        await session.execute(
            insert(Event)
            .values(
                tenant_id=tenant_id,
                created_at=at,
                occurred_at=at,
                actor_type=actor.type,
                actor_id=actor.id,
                type=type,
                source_type=source_type,
                source_id=source_id,
                payload=plain(payload or {}),
                contact_id=contact_id,
                opportunity_id=opportunity_id,
                conversation_id=conversation_id,
                simulated=simulated,
            )
            .returning(Event.position)
        )
    ).scalar_one()
    await session.execute(
        text("select pg_notify(:channel, :message)"),
        {"channel": EVENTS_CHANNEL, "message": f"{tenant_id} {position}"},
    )
    return position
