"""Background jobs, kept in PostgreSQL (task 1.7).

A job is added in the same transaction as the change that causes it, so the jobs table is also
the outbox: a rolled-back change never leaves a job behind. Workers lease due jobs with
`FOR UPDATE SKIP LOCKED` (through `crm_lease_jobs`, which sees every workspace), run each in a
transaction inside its own workspace, and mark it done in that same transaction. A worker that
dies leaves its lease to expire, and the job runs again. Failures retry with backoff until
`max_attempts`, then the job is marked failed.
"""

import logging
import traceback
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..clock import Clock
from ..db import set_tenant
from .history import SYSTEM, Actor, append_event, audit
from .models import Job

JOBS_CHANNEL = "crm_jobs"
BACKOFF_BASE_S, BACKOFF_MAX_S = 5, 3600

log = logging.getLogger("crm.jobs")


@dataclass
class JobContext:
    """What a job handler gets: its job, and a transaction inside the job's workspace."""

    session: AsyncSession
    tenant_id: uuid.UUID
    job_id: uuid.UUID
    attempt: int
    clock: Clock
    actor: Actor = SYSTEM

    def now(self) -> datetime:
        return self.clock.now()

    async def audit(self, action, entity_type, entity_id, before=None, after=None) -> None:
        await audit(
            self.session,
            tenant_id=self.tenant_id,
            at=self.now(),
            actor=self.actor,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            before=before,
            after=after,
            request_id=f"job:{self.job_id}",
        )

    async def emit(self, type, source_type=None, source_id=None, payload=None, **links) -> int:
        return await append_event(
            self.session,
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
        return await enqueue(self.session, self.tenant_id, self.now(), topic, payload, **options)


Handler = Callable[[JobContext, dict], Awaitable[None]]
HANDLERS: dict[str, Handler] = {}


def handler(topic: str) -> Callable[[Handler], Handler]:
    """Register the function that runs jobs of this topic."""

    def register(fn: Handler) -> Handler:
        if topic in HANDLERS and HANDLERS[topic] is not fn:
            raise RuntimeError(f"two handlers for job topic {topic!r}")
        HANDLERS[topic] = fn
        return fn

    return register


async def enqueue(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    now: datetime,
    topic: str,
    payload: dict,
    *,
    dedupe_key: str | None = None,
    delay: timedelta = timedelta(0),
    max_attempts: int = 5,
) -> uuid.UUID | None:
    """Add a job in the caller's transaction. With a dedupe key, a pending job with the same
    topic and key is kept instead, and None is returned."""
    stmt = (
        insert(Job)
        .values(
            tenant_id=tenant_id,
            created_at=now,
            topic=topic,
            payload=payload,
            dedupe_key=dedupe_key,
            available_at=now + delay,
            max_attempts=max_attempts,
        )
        .returning(Job.id)
    )
    if dedupe_key is not None:
        stmt = stmt.on_conflict_do_nothing(
            index_elements=["tenant_id", "topic", "dedupe_key"],
            index_where=text("dedupe_key is not null and done_at is null and failed_at is null"),
        )
    job_id = (await session.execute(stmt)).scalar_one_or_none()
    await session.execute(text("select pg_notify(:channel, '')"), {"channel": JOBS_CHANNEL})
    return job_id


def backoff(attempt: int) -> timedelta:
    return timedelta(seconds=min(BACKOFF_BASE_S * 2 ** max(attempt - 1, 0), BACKOFF_MAX_S))


async def run_pending(
    sessions: async_sessionmaker[AsyncSession],
    clock: Clock,
    worker_id: str,
    *,
    limit: int = 20,
    lease_s: int = 60,
) -> int:
    """Lease and run the jobs that are due now. Returns how many ran, whatever their outcome."""
    async with sessions() as session, session.begin():
        await session.execute(text("select crm_fail_exhausted_jobs(:now)"), {"now": clock.now()})
        leased = (
            await session.execute(
                text(
                    "select id, tenant_id, topic, payload, attempts, max_attempts"
                    " from crm_lease_jobs(:worker, :now, :lease, :limit)"
                ),
                {"worker": worker_id, "now": clock.now(), "lease": lease_s, "limit": limit},
            )
        ).all()
    for job in leased:
        await _run_one(sessions, clock, worker_id, job)
    return len(leased)


async def _run_one(sessions, clock: Clock, worker_id: str, job) -> None:
    error = None
    try:
        fn = HANDLERS.get(job.topic)
        if fn is None:
            raise LookupError(f"no handler for job topic {job.topic!r}")
        async with sessions() as session, session.begin():
            await set_tenant(session, job.tenant_id)
            ctx = JobContext(session, job.tenant_id, job.id, job.attempts, clock)
            await fn(ctx, job.payload)
            done = await session.execute(
                update(Job)
                .where(Job.id == job.id, Job.leased_by == worker_id)
                .values(done_at=clock.now(), leased_by=None, lease_expires_at=None)
            )
            if done.rowcount != 1:
                # The lease expired and another worker took the job; undo this run.
                raise LeaseLost(f"job {job.id} was leased by another worker")
        return
    except LeaseLost:
        log.warning("job %s: lease lost; its effects were rolled back", job.id)
        return
    except Exception as exc:  # a failing handler must not stop the worker
        error = "".join(traceback.format_exception_only(exc)).strip()[:2000]
        log.warning("job %s (%s) attempt %s failed: %s", job.id, job.topic, job.attempts, error)
    now = clock.now()
    final = job.attempts >= job.max_attempts
    async with sessions() as session, session.begin():
        await set_tenant(session, job.tenant_id)
        await session.execute(
            update(Job)
            .where(Job.id == job.id, Job.leased_by == worker_id)
            .values(
                last_error=error,
                leased_by=None,
                lease_expires_at=None,
                available_at=now + backoff(job.attempts),
                failed_at=now if final else None,
            )
        )


class LeaseLost(RuntimeError):
    pass
