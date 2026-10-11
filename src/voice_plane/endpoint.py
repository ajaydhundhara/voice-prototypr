"""Single endpointing path driven by Silero probabilities, not Silero's turn events."""

from collections import deque
from dataclasses import dataclass

from .config import Settings


@dataclass
class Boundary:
    kind: str
    audio: bytes = b""
    silence_ms: float = 0  # trailing audio silence that closed the utterance
    speech_ms: float = 0  # caller speech in the utterance; set for backchannels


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
        self.over_agent = False  # the caller's latest speech frame played over the agent
        self.pre.clear()
        self.pre_bytes = 0

    def feed(self, pcm: bytes, probability: float, agent_speaking: bool = False) -> list[Boundary]:
        """`agent_speaking` is whether the agent's reply is playing as this frame arrives."""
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
            self.over_agent = agent_speaking
            events.append(Boundary("speech_started"))
        else:
            self.elapsed_ms += ms
            if not self.oversized:
                self.audio.extend(pcm)
            if speaking:
                self.speech_ms += ms
                self.run_ms += ms
                self.silence_ms = 0
                self.over_agent = agent_speaking
            else:
                self.run_ms = 0
                self.silence_ms += ms
        # Over the agent's voice, short "हम्म" or "हां जी" means the caller is listening.
        barge_in_ms = self.s.vad_backchannel_ms if agent_speaking else self.s.vad_barge_in_ms
        if self.run_ms >= barge_in_ms and not self.barged:
            self.barged = True
            events.append(Boundary("interrupt"))
        if self.elapsed_ms >= self.s.vad_max_utterance_ms and not self.oversized:
            self.oversized = True
            self.audio.clear()
            events.append(Boundary("too_long"))
        if self.silence_ms >= self.s.vad_silence_ms:
            if self.oversized:
                events.append(Boundary("discarded", silence_ms=self.silence_ms))
            elif self.over_agent and not self.barged:
                # Ended while the agent was still talking, and too short to interrupt it.
                events.append(
                    Boundary("backchannel", silence_ms=self.silence_ms, speech_ms=self.speech_ms)
                )
            else:
                events.append(Boundary("utterance", bytes(self.audio), self.silence_ms))
            self.reset()
        return events
