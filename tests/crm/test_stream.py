"""Task 1.9: the live stream, fed by database notifications, with replay and resync."""

import asyncio
import uuid

import pytest

from crm.db import set_tenant
from crm.platform import jobs, stream


@jobs.handler("test.announce")
async def announce(ctx, payload):
    await ctx.emit("test.announced", payload={"by": "worker"})


class Browser:
    """Enough of a request for the stream: headers, and whether the browser has gone."""

    def __init__(self, last_event_id: int | None = None):
        self.headers = {} if last_event_id is None else {"last-event-id": str(last_event_id)}
        self.gone = False

    async def is_disconnected(self) -> bool:
        return self.gone


async def rename(admin, name: str) -> dict:
    tenant = (await admin.request("GET", "/v1/tenants/current")).json()
    response = await admin.request(
        "PATCH",
        "/v1/tenants/current",
        json={"expected_revision": tenant["revision"], "name": name},
    )
    return response.json()


async def next_message(subscriber, within: float = 1.0) -> stream.Message:
    return await asyncio.wait_for(subscriber.queue.get(), within)


async def ready(crm) -> stream.Hub:
    await asyncio.wait_for(crm.app.state.stream_ready.wait(), 5)
    return crm.app.state.hub


async def test_a_change_by_one_session_reaches_another_within_a_second(crm, a, b, login):
    hub = await ready(crm)
    watching = hub.subscribe(uuid.UUID(a.id), frozenset({"salesperson"}))
    elsewhere = hub.subscribe(uuid.UUID(b.id), frozenset({"admin"}))
    await rename(await login(a, "admin"), "Alpha Homes")
    message = await next_message(watching)
    assert message.type == "tenant.updated"
    assert message.data["record"]["name"] == "Alpha Homes"
    assert elsewhere.queue.empty()  # another workspace hears nothing


async def test_a_change_by_the_job_worker_reaches_the_stream(crm, a):
    hub = await ready(crm)
    watching = hub.subscribe(uuid.UUID(a.id), frozenset({"admin"}))
    async with crm.app.state.sessions() as db, db.begin():
        await set_tenant(db, uuid.UUID(a.id))
        await jobs.enqueue(db, uuid.UUID(a.id), crm.clock.now(), "test.announce", {})
    assert await crm.run_pending_jobs() == 1
    message = await next_message(watching)
    assert message.type == "test.announced"
    assert message.data["payload"] == {"by": "worker"}


async def collect(generator, count: int, within: float = 2.0) -> list[str]:
    chunks = []

    async def take():
        async for chunk in generator:
            chunks.append(chunk)
            if len(chunks) == count:
                return

    await asyncio.wait_for(take(), within)
    await generator.aclose()
    return chunks


async def test_a_reconnect_replays_what_it_missed(crm, a, login):
    hub = await ready(crm)
    admin = await login(a, "admin")
    watching = hub.subscribe(uuid.UUID(a.id), frozenset({"admin"}))
    await rename(admin, "First")
    seen = (await next_message(watching)).position
    hub.unsubscribe(watching)
    await rename(admin, "Second")
    await rename(admin, "Third")
    chunks = await collect(
        stream.events_for(Browser(seen), hub, uuid.UUID(a.id), frozenset({"admin"})), 3
    )
    assert [c.split("\n")[1] for c in chunks[:2]] == ["event: tenant.updated"] * 2
    positions = [int(c.split("\n")[0].removeprefix("id: ")) for c in chunks[:2]]
    assert seen < positions[0] < positions[1]
    # A replayed event carries its record as it is now, so both show the latest name.
    assert all('"name":"Third"' in c for c in chunks[:2])
    assert chunks[2] == ": connected\n\n"


async def test_a_reconnect_from_too_far_back_is_told_to_resync(crm, a, login, monkeypatch):
    hub = await ready(crm)
    admin = await login(a, "admin")
    await rename(admin, "One")
    await rename(admin, "Two")
    monkeypatch.setattr(stream, "REPLAY_LIMIT", 1)
    chunks = await collect(
        stream.events_for(Browser(0), hub, uuid.UUID(a.id), frozenset({"admin"})), 1
    )
    assert chunks == ["id: 0\nevent: resync\ndata: {}\n\n"]


async def test_live_events_follow_the_replay_without_repeats(crm, a, login):
    hub = await ready(crm)
    admin = await login(a, "admin")
    events = stream.events_for(Browser(0), hub, uuid.UUID(a.id), frozenset({"admin"}))
    assert await asyncio.wait_for(anext(events), 1) == ": connected\n\n"
    await rename(admin, "Live")
    chunk = await asyncio.wait_for(anext(events), 1)
    assert '"name":"Live"' in chunk
    await events.aclose()
    assert not hub.subscribers  # closing the stream unsubscribes it


@pytest.mark.parametrize("last_event_id", ["not-a-number"])
async def test_an_unreadable_last_event_id_gets_resync(crm, a, last_event_id):
    hub = await ready(crm)
    browser = Browser()
    browser.headers = {"last-event-id": last_event_id}
    chunks = await collect(stream.events_for(browser, hub, uuid.UUID(a.id), frozenset()), 1)
    assert "event: resync" in chunks[0]
