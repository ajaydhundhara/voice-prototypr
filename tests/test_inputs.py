import asyncio
from dataclasses import dataclass

from voice_plane.inputs import InputTracks


@dataclass
class Track:
    sid: str


class Harness:
    def __init__(self):
        self.captured: list[str] = []
        self.running: set[str] = set()
        self.suspends = 0
        self.suspend_gate: asyncio.Event | None = None
        self.now = 0.0
        self.inputs = InputTracks(self.capture, self.on_suspend, clock=lambda: self.now)

    async def capture(self, track):
        self.captured.append(track.sid)
        self.running.add(track.sid)
        try:
            await asyncio.Event().wait()
        finally:
            self.running.discard(track.sid)

    async def on_suspend(self):
        self.suspends += 1
        if self.suspend_gate:
            await self.suspend_gate.wait()


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


async def test_captures_one_microphone_and_ignores_duplicates():
    h = Harness()
    h.inputs.subscribed(Track("a"))
    h.inputs.subscribed(Track("b"))
    await settle()
    assert h.captured == ["a"] and h.running == {"a"} and h.inputs.joined
    await h.inputs.close()
    assert not h.running


async def test_resumed_connection_restarts_capture_without_new_subscription_event():
    h = Harness()
    mic = Track("a")
    h.inputs.subscribed(mic)
    await settle()
    h.inputs.suspend_soon()  # worker "reconnecting"
    await settle()
    assert not h.running and h.suspends == 1
    await h.inputs.resume([mic])  # worker "reconnected"; no track_subscribed is emitted
    await settle()
    assert h.running == {"a"} and h.captured == ["a", "a"]
    await h.inputs.close()


async def test_resume_waits_for_a_pending_suspend():
    h = Harness()
    mic = Track("a")
    h.inputs.subscribed(mic)
    await settle()
    h.suspend_gate = asyncio.Event()
    h.inputs.suspend_soon()
    resumed = asyncio.create_task(h.inputs.resume([mic]))
    await settle()
    assert not resumed.done()
    h.suspend_gate.set()
    await resumed
    await settle()
    assert h.running == {"a"}
    await h.inputs.close()


async def test_rejoin_during_pending_suspend_is_not_lost():
    h = Harness()
    h.inputs.subscribed(Track("old"))
    await settle()
    h.suspend_gate = asyncio.Event()
    h.inputs.participant_left()
    h.inputs.subscribed(Track("new"))  # browser rejoins before cleanup finishes
    h.suspend_gate.set()
    await settle()
    assert h.running == {"new"} and h.inputs.current == "new"
    await h.inputs.close()


async def test_absence_is_timed_from_participant_leaving_until_rejoin():
    h = Harness()
    h.inputs.subscribed(Track("a"))
    await settle()
    assert h.inputs.absent_for() == 0
    h.now = 100.0
    h.inputs.participant_left()
    h.now = 115.0
    assert h.inputs.absent_for() == 15
    h.inputs.participant_joined()
    assert h.inputs.absent_for() == 0
    await h.inputs.close()
