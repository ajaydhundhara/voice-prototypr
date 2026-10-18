"""Stand-ins for the clock, LiveKit dispatch and the model provider."""

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta

from .core import NotYetBuilt


class FakeClock:
    """The only clock the backend may read in tests. Times are timezone-aware."""

    def __init__(self, start: datetime):
        if start.tzinfo is None:
            raise ValueError("the clock needs a timezone-aware time")
        self._now = start

    def now(self) -> datetime:
        return self._now

    def advance(self, **delta: float) -> datetime:
        return self.set(self._now + timedelta(**delta))

    def set(self, moment: datetime) -> datetime:
        if moment < self._now:
            raise ValueError("the clock only moves forward")
        self._now = moment
        return self._now


@dataclass(frozen=True)
class Dispatch:
    conversation_id: str
    token: str
    details: dict


class FakeDispatcher:
    """Stands in for creating a LiveKit room and dispatching the voice worker into it.

    The backend calls `await dispatch(conversation_id=, token=, ...)` when a call starts, and
    `await close(conversation_id=, ...)` when a person ends a call from the CRM.
    """

    def __init__(self):
        self.dispatched: list[Dispatch] = []
        self.closed: list[str] = []

    async def dispatch(self, *, conversation_id, token: str, **details) -> None:
        self.dispatched.append(Dispatch(str(conversation_id), token, details))

    async def close(self, *, conversation_id, **details) -> None:
        self.closed.append(str(conversation_id))

    def last(self) -> Dispatch:
        if not self.dispatched:
            raise NotYetBuilt("a voice worker dispatched for the call")
        return self.dispatched[-1]


@dataclass
class ModelResult:
    output: dict
    model: str = "fake-model"
    input_tokens: int = 1000
    output_tokens: int = 100
    cached_tokens: int = 0


# A neutral answer for each agent in the schema, so a step that does not care what an agent
# says still runs.
DEFAULT_OUTPUTS: dict[str, dict] = {
    "post_call": {
        "summary": {},
        "text": "",
        "observations": [],
        "outcome_consistent": True,
        "suggestions": [],
    },
    "opportunity_brief": {"points": [], "text": ""},
    "reply_draft": {"text": ""},
    "message_classifier": {"label": "question", "confidence": 0.9},
    "daily_plan": {"points": [], "text": ""},
    "copilot": {"text": ""},
}


class FakeModel:
    """Stands in for the model provider behind the agent layer's interface (task 5.1).

    The backend calls `await run(agent, input=..., ...)` and gets a `ModelResult`. An agent
    answers with what was scripted for it, in order, and then with its neutral default.
    """

    def __init__(self):
        self.calls: list[tuple[str, object]] = []
        self._scripted: dict[str, list[dict]] = {}

    def script(self, agent: str, output: dict) -> None:
        self._scripted.setdefault(agent, []).append(output)

    async def run(self, agent: str, *, input: object, **options) -> ModelResult:
        self.calls.append((agent, input))
        queued = self._scripted.get(agent)
        if queued:
            return ModelResult(output=queued.pop(0))
        if agent not in DEFAULT_OUTPUTS:
            raise LookupError(f"no output scripted or defaulted for agent {agent!r}")
        return ModelResult(output=deepcopy(DEFAULT_OUTPUTS[agent]))
