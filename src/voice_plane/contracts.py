from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Transcript:
    text: str
    confidence: float | None = None


@dataclass(frozen=True)
class PCM:
    data: bytes
    sample_rate: int


class Recognizer(Protocol):
    async def transcribe(self, audio: bytes) -> Transcript: ...


class Conversation(Protocol):
    def stream(self, history: list[dict[str, str]]) -> AsyncIterator[str]: ...


class Synthesizer(Protocol):
    def stream(self, text: str) -> AsyncIterator[PCM]: ...


class SegmentValidator(Protocol):
    def allow(self, text: str) -> bool: ...


class Playback(Protocol):
    async def write(self, chunk: PCM) -> None: ...
    async def drain(self) -> None: ...
    def clear(self) -> None: ...


@dataclass(frozen=True)
class ScriptEnd:
    """A line the reply model speaks verbatim to finish a call. `outcome` is recorded for the
    call; `action` is the side effect the line claims, if any, so it can be requested when the
    line is actually spoken. See docs/specs/call-script.md."""

    line: str
    outcome: str
    action: str | None = None
