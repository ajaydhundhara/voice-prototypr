"""Single endpointing path driven by Silero probabilities, not Silero's turn events."""

from collections import deque
from dataclasses import dataclass

from .config import Settings


@dataclass
class Boundary:
    kind: str
    audio: bytes = b""
    silence_ms: float = 0  # trailing audio silence that closed the utterance


class Endpointer:
    def __init__(self, settings: Settings):
        self.s = settings
        self.pre: deque[bytes] = deque()
        self.pre_bytes = 0
        self.reset()

    def reset(self):
        self.audio = bytearray()
        self.speech_ms = self.silence_ms = self.elapsed_ms = self.run_ms = 0.0
        self.active = self.barged = self.oversized = False
        self.pre.clear()
        self.pre_bytes = 0

    def feed(self, pcm: bytes, probability: float) -> list[Boundary]:
        ms = len(pcm) / 32  # mono 16kHz signed 16-bit
        speaking = probability >= 0.5
        events = []
        if not self.active:
            self.pre.append(pcm)
            self.pre_bytes += len(pcm)
            # Keep pre-roll plus speech candidate; trim only oldest whole frames.
            limit = (self.s.vad_pre_roll_ms + self.s.vad_min_speech_ms) * 32
            while self.pre and self.pre_bytes > limit:
                self.pre_bytes -= len(self.pre.popleft())
            self.run_ms = self.run_ms + ms if speaking else 0
            if self.run_ms < self.s.vad_min_speech_ms:
                return events
            self.active = True
            self.audio = bytearray(b"".join(self.pre))
            self.speech_ms = self.elapsed_ms = self.run_ms
            events.append(Boundary("speech_started"))
        else:
            self.elapsed_ms += ms
            if not self.oversized:
                self.audio.extend(pcm)
            if speaking:
                self.speech_ms += ms
                self.run_ms += ms
                self.silence_ms = 0
            else:
                self.run_ms = 0
                self.silence_ms += ms
        if self.run_ms >= self.s.vad_barge_in_ms and not self.barged:
            self.barged = True
            events.append(Boundary("interrupt"))
        if self.elapsed_ms >= self.s.vad_max_utterance_ms and not self.oversized:
            self.oversized = True
            self.audio.clear()
            events.append(Boundary("too_long"))
        if self.silence_ms >= self.s.vad_silence_ms:
            events.append(
                Boundary(
                    "discarded" if self.oversized else "utterance",
                    bytes(self.audio),
                    self.silence_ms,
                )
            )
            self.reset()
        return events
