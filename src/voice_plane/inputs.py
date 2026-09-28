"""Browser microphone subscription lifecycle, free of LiveKit types so it can be tested."""

import asyncio
import time
from collections.abc import Awaitable, Callable, Iterable
from typing import Any


class InputTracks:
    """Captures at most one browser microphone track across disconnects and reconnects.

    `capture(track)` runs until cancelled. `on_suspend()` stops in-flight work when input is
    lost. Callers filter tracks to the session's browser microphone before passing them in.
    """

    def __init__(
        self,
        capture: Callable[[Any], Awaitable[None]],
        on_suspend: Callable[[], Awaitable[None]],
        clock: Callable[[], float] = time.monotonic,
    ):
        self.capture, self.on_suspend, self.clock = capture, on_suspend, clock
        self.current: str | None = None
        self.joined = False
        self.disconnected_at: float | None = None
        self.captures: set[asyncio.Task] = set()
        self.waiting: set[asyncio.Task] = set()
        self.suspending: asyncio.Task | None = None

    def _spawn(self, tasks: set[asyncio.Task], coroutine) -> asyncio.Task:
        task = asyncio.create_task(coroutine)
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return task

    async def _settled(self):
        while self.suspending and not self.suspending.done():
            await asyncio.gather(self.suspending, return_exceptions=True)

    def subscribed(self, track):
        if self.suspending and not self.suspending.done():
            # A pending suspend would cancel this capture; start it once suspend finishes.
            self._spawn(self.waiting, self._subscribe_after_suspend(track))
            return
        if self.current is not None:
            return
        self.joined, self.disconnected_at, self.current = True, None, track.sid
        self._spawn(self.captures, self.capture(track))

    async def _subscribe_after_suspend(self, track):
        await self._settled()
        self.subscribed(track)

    def suspend_soon(self):
        self.suspending = asyncio.create_task(self._suspend())

    async def _suspend(self):
        await self.on_suspend()
        for task in list(self.captures):
            task.cancel()
        await asyncio.gather(*self.captures, return_exceptions=True)
        self.current = None

    async def resume(self, existing: Iterable):
        # A resumed connection does not emit track_subscribed again for tracks that stayed
        # subscribed, so capture restarts from the current subscriptions.
        await self._settled()
        for track in existing:
            self.subscribed(track)

    def participant_left(self):
        self.disconnected_at = self.clock()
        self.suspend_soon()

    def participant_joined(self):
        self.disconnected_at = None

    def absent_for(self) -> float:
        return 0 if self.disconnected_at is None else self.clock() - self.disconnected_at

    async def close(self):
        tasks = [*self.captures, *self.waiting]
        if self.suspending:
            tasks.append(self.suspending)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
