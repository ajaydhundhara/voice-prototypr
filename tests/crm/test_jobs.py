"""Task 1.7: background jobs leased from PostgreSQL."""

import asyncio
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, text

from crm.db import set_tenant
from crm.platform import jobs
from crm.platform.models import Job

ran: list[tuple[str, int]] = []


@jobs.handler("test.record")
async def record(ctx, payload):
    await asyncio.sleep(payload.get("sleep", 0))
    ran.append((payload["name"], ctx.attempt))
    await ctx.emit("test.recorded", payload={"name": payload["name"]})


@jobs.handler("test.fail")
async def fail(ctx, payload):
    raise RuntimeError("this job always fails")


@pytest.fixture(autouse=True)
def clear():
    ran.clear()


async def add(crm, tenant_id, topic, payload, *, rollback=False, **options):
    async with crm.app.state.sessions() as db:
        await db.begin()
        await set_tenant(db, uuid.UUID(tenant_id))
        job_id = await jobs.enqueue(
            db, uuid.UUID(tenant_id), crm.clock.now(), topic, payload, **options
        )
        await (db.rollback() if rollback else db.commit())
    return job_id


async def job(crm, tenant_id, job_id) -> Job:
    async with crm.app.state.sessions() as db, db.begin():
        await set_tenant(db, uuid.UUID(tenant_id))
        return (await db.execute(select(Job).where(Job.id == job_id))).scalar_one()


async def test_a_job_runs_once_inside_its_workspace(crm, a):
    job_id = await add(crm, a.id, "test.record", {"name": "one"})
    assert await crm.run_pending_jobs() == 1
    assert await crm.run_pending_jobs() == 0
    assert ran == [("one", 1)]
    assert (await job(crm, a.id, job_id)).done_at is not None


async def test_a_job_added_in_a_rolled_back_transaction_never_runs(crm, a):
    await add(crm, a.id, "test.record", {"name": "ghost"}, rollback=True)
    assert await crm.run_pending_jobs() == 0
    assert ran == []


async def test_two_workers_never_take_the_same_job(crm, a, b):
    for n in range(12):
        await add(crm, (a.id, b.id)[n % 2], "test.record", {"name": str(n), "sleep": 0.01})
    sessions, clock = crm.app.state.sessions, crm.clock
    first, second = await asyncio.gather(
        jobs.run_pending(sessions, clock, "worker-1", limit=8),
        jobs.run_pending(sessions, clock, "worker-2", limit=8),
    )
    while await crm.run_pending_jobs():
        pass
    names = [name for name, _ in ran]
    assert sorted(names, key=int) == [str(n) for n in range(12)]
    assert first + second <= 12


async def test_a_job_whose_worker_died_runs_again_after_its_lease(crm, a):
    job_id = await add(crm, a.id, "test.record", {"name": "survivor"})
    async with crm.app.state.sessions() as db, db.begin():
        leased = (
            await db.execute(
                text("select id from crm_lease_jobs('dead-worker', :now, 60, 10)"),
                {"now": crm.clock.now()},
            )
        ).all()
    assert [row.id for row in leased] == [job_id]
    assert await crm.run_pending_jobs() == 0  # still leased by the dead worker
    crm.clock.advance(seconds=61)
    assert await crm.run_pending_jobs() == 1
    assert ran == [("survivor", 2)]


async def test_failures_retry_with_backoff_then_the_job_is_marked_failed(crm, a):
    job_id = await add(crm, a.id, "test.fail", {}, max_attempts=2)
    assert await crm.run_pending_jobs() == 1
    first = await job(crm, a.id, job_id)
    assert first.failed_at is None and "always fails" in first.last_error
    assert await crm.run_pending_jobs() == 0  # waiting out the backoff
    crm.clock.set(first.available_at + timedelta(seconds=1))
    assert await crm.run_pending_jobs() == 1
    assert (await job(crm, a.id, job_id)).failed_at is not None
    crm.clock.advance(hours=2)
    assert await crm.run_pending_jobs() == 0


async def test_a_pending_job_with_the_same_dedupe_key_is_kept(crm, a):
    first = await add(crm, a.id, "test.record", {"name": "a"}, dedupe_key="same")
    second = await add(crm, a.id, "test.record", {"name": "b"}, dedupe_key="same")
    assert first is not None and second is None
    assert await crm.run_pending_jobs() == 1
    assert ran == [("a", 1)]
