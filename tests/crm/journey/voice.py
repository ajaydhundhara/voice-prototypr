"""A stand-in for the voice worker, speaking to the backend's internal API (task 3.3).

It does what the real worker will do in its CRM mode, without audio or a model: fetch the
compiled call, post numbered turns in small batches, ask for the actions a line promised, and
report the end.
"""

from .api import Api
from .core import check, field, iso
from .fakes import Dispatch, FakeClock

SECONDS_PER_TURN = 6


class FakeVoiceWorker:
    def __init__(self, app, dispatch: Dispatch, clock: FakeClock, batch_size: int = 4):
        self.api = Api(
            app,
            origin=None,
            idempotency=False,
            headers={"authorization": f"Bearer {dispatch.token}"},
        )
        self.conversation_id = dispatch.conversation_id
        self.clock = clock
        self.batch_size = batch_size
        self.started_at = clock.now()
        self.seq = 0
        self.context: dict = {}
        self.pending: list[dict] = []
        self.batches: list[dict] = []

    @property
    def path(self) -> str:
        return f"/internal/v1/conversations/{self.conversation_id}"

    async def aclose(self) -> None:
        await self.api.aclose()

    async def fetch_context(self) -> dict:
        self.context = await self.api.get(f"{self.path}/context")
        return self.context

    async def agent(self, text: str, origin: str = "scripted") -> int:
        return await self._turn("agent", text, origin)

    async def customer(self, text: str) -> int:
        return await self._turn("customer", text, None)

    async def _turn(self, speaker: str, text: str, origin: str | None) -> int:
        self.clock.advance(seconds=SECONDS_PER_TURN)
        self.seq += 1
        payload = {
            "speaker": speaker,
            "text": text,
            "origin": origin,
            "complete": True,
            "interrupted": False,
        }
        self.pending.append(
            {"seq": self.seq, "kind": "turn", "at": iso(self.clock.now()), "payload": payload}
        )
        if len(self.pending) >= self.batch_size:
            await self.flush()
        return self.seq

    async def flush(self) -> None:
        if not self.pending:
            return
        batch = {"events": self.pending}
        answer = await self.api.post(f"{self.path}/events", json=batch)
        check(
            field(answer, "stored_through") == self.pending[-1]["seq"],
            "the events answer saying they were stored up to the last sequence number",
        )
        self.batches.append(batch)
        self.pending = []

    async def resend_last_batch(self) -> object:
        """What the worker does after a timeout: send the same batch again."""
        return await self.api.post(f"{self.path}/events", json=self.batches[-1])

    async def request_action(self, type: str, arguments: dict, *, turn_seq: int) -> object:
        await self.flush()
        return await self.api.post(
            f"{self.path}/actions",
            json={
                "type": type,
                "arguments": arguments,
                "idempotency_key": f"{self.conversation_id}:{turn_seq}:{type}",
                "turn_seq": turn_seq,
                "ownership_epoch": field(self.context, "ownership_epoch"),
            },
        )

    async def end(self, outcome: str, ended_reason: str = "script_complete") -> object:
        await self.flush()
        seconds = int((self.clock.now() - self.started_at).total_seconds())
        return await self.api.post(
            f"{self.path}/end",
            json={
                "outcome": outcome,
                "ended_reason": ended_reason,
                "last_seq": self.seq,
                "duration_seconds": seconds,
            },
        )
