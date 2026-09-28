import asyncio
import time
from collections.abc import Awaitable, Callable
from contextlib import aclosing

from .contracts import Conversation, Playback, Recognizer, SegmentValidator, Synthesizer
from .speech import sentences

DISCLOSURE = (
    "Namaste, main ek AI voice assistant hoon. Aap Hindi ya English mein baat kar sakte hain."
)
CLARIFY = "Maaf kijiye, awaaz samajh nahi aayi. Kripya ek baar phir kahiye."
SHORTER = "Kripya apni baat thodi chhoti karke kahiye."
# Speech the caller continued before it was answered is carried into the next turn.
CARRY_AUDIO_BYTES = 20 * 16000 * 2  # 20 s of mono 16 kHz s16le
CARRY_TEXT_CHARS = 2000


class Engine:
    def __init__(
        self,
        session: str,
        asr: Recognizer,
        llm: Conversation,
        tts: Synthesizer,
        validator: SegmentValidator,
        playback: Playback,
        emit: Callable[[dict], Awaitable[None]],
    ):
        self.session, self.asr, self.llm, self.tts = session, asr, llm, tts
        self.validator, self.playback, self.emit = validator, playback, emit
        self.turn = self.generation = self.sequence = 0
        self.task: asyncio.Task | None = None
        self.history: list[dict[str, str]] = []
        self.closed = False
        self.failures = 0
        self.state = "idle"
        self.carry_audio = b""
        self.carry_text: list[str] = []
        self.speech_ended_at: float | None = None

    async def event(self, kind: str, **payload):
        if kind == "response_state":
            self.state = payload["state"]
        self.sequence += 1
        await self.emit(
            {
                "session": self.session,
                "turn": self.turn,
                "generation": self.generation,
                "sequence": self.sequence,
                "type": kind,
                "at": time.time(),
                **payload,
            }
        )

    async def interrupt(self, reason: str = "caller_speech"):
        detected_at = time.time()
        started = time.perf_counter()
        prior_state = self.state
        self.generation += 1  # fence before any await or playback side effect
        self.playback.clear()
        clear_ms = (time.perf_counter() - started) * 1000
        task, self.task = self.task, None
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if not self.closed:
            await self.event(
                "interrupted",
                reason=reason,
                detected_at=detected_at,
                clear_ms=clear_ms,
                prior_state=prior_state,
            )
            await self.event("response_state", state="idle")

    async def submit(
        self,
        audio: bytes | None = None,
        text: str | None = None,
        speech_ended_at: float | None = None,
    ):
        """`speech_ended_at` is the wall-clock time the caller stopped speaking."""
        if self.closed:
            return
        await self.interrupt("new_turn")
        self.turn += 1
        generation = self.generation
        self.speech_ended_at = speech_ended_at
        if speech_ended_at is not None:
            await self.event("turn_started", speech_ended_at=speech_ended_at)
        self.task = asyncio.create_task(self._respond(generation, audio, text))

    async def say(self, text: str):
        await self.interrupt("announcement")
        self.task = asyncio.create_task(self._announcement(self.generation, text))

    async def _announcement(self, generation: int, text: str):
        try:
            for sentence in text.split(". "):
                await self._speak(
                    generation, sentence if sentence.endswith(".") else sentence + "."
                )
            if generation == self.generation:
                await self.event("response_state", state="idle")
        except asyncio.CancelledError:
            raise
        except Exception:
            await self.event("error", code="speech_unavailable")
            await self.event("response_state", state="idle")

    async def _speak(self, generation: int, text: str, on_audio=None):
        """`on_audio` runs once the segment's first audio frame reaches playback."""
        if generation != self.generation or self.closed:
            return
        if not self.validator.allow(text):
            raise ValueError("segment_rejected")
        await self.event("segment", text=text)
        started = time.perf_counter()
        first = True
        async with aclosing(self.tts.stream(text)) as stream:
            async for chunk in stream:
                if generation != self.generation or self.closed:
                    return
                if first:
                    await self.event(
                        "metric",
                        name="first_tts_chunk_ms",
                        value=(time.perf_counter() - started) * 1000,
                    )
                    if self.speech_ended_at is not None:
                        # Server-side: first frame handed to LiveKit, not audible onset.
                        await self.event(
                            "metric",
                            name="speech_end_to_first_audio_ms",
                            value=(time.time() - self.speech_ended_at) * 1000,
                        )
                        self.speech_ended_at = None
                    await self.event("response_state", state="speaking")
                    first = False
                    if on_audio:
                        on_audio()
                await self.playback.write(chunk)
        if first:
            raise ValueError("empty_speech")
        await self.playback.drain()
        if generation == self.generation:
            await self.event("segment_emitted", text=text)

    async def _respond(self, generation: int, audio: bytes | None, text: str | None):
        produced: list[str] = []
        completed = False
        user_text = None
        earlier, self.carry_text = self.carry_text, []
        if audio is not None and self.carry_audio:
            audio, self.carry_audio = self.carry_audio + audio, b""
        try:
            await self.event("response_state", state="thinking")
            if text is None:
                start = time.perf_counter()
                try:
                    async with asyncio.timeout(15):
                        result = await self.asr.transcribe(audio or b"")
                    if generation != self.generation:
                        return
                    text = result.text
                    if not text.strip():
                        raise ValueError("empty_transcript")
                    await self.event(
                        "metric", name="asr_ms", value=(time.perf_counter() - start) * 1000
                    )
                except Exception:
                    if generation != self.generation:
                        return
                    self.failures += 1
                    await self.event("error", code="recognition_failed")
                    if self.failures <= 2:
                        await self._speak(generation, CLARIFY.split(". ")[0] + ".")
                    return
            if generation != self.generation:
                return
            self.failures = 0
            user_text = text
            await self.event("transcript", role="user", text=text, confidence=None)
            prompt = " ".join([*earlier, text])
            queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=1)
            start = time.perf_counter()

            async def produce():
                first = True
                messages = [*self.history, {"role": "user", "content": prompt}]
                async with aclosing(self.llm.stream(messages)) as tokens:
                    async for segment in sentences(tokens):
                        if generation != self.generation:
                            return
                        if first:
                            await self.event(
                                "metric",
                                name="first_segment_ms",
                                value=(time.perf_counter() - start) * 1000,
                            )
                            first = False
                        await queue.put(segment)
                await queue.put(None)

            async def consume():
                while (segment := await queue.get()) is not None:
                    # History records only what began playing, never rejected or unplayed text.
                    await self._speak(generation, segment, lambda s=segment: produced.append(s))

            async with asyncio.timeout(120), asyncio.TaskGroup() as group:
                group.create_task(produce())
                group.create_task(consume())
            if not produced:
                raise ValueError("no_complete_segment")
            completed = generation == self.generation
        except asyncio.CancelledError:
            raise
        except Exception:
            if generation == self.generation:
                await self.event("error", code="response_failed")
        finally:
            superseded = generation != self.generation
            if superseded and not produced and not self.closed:
                # The caller kept talking before hearing a reply; answer both parts together.
                if user_text is None and audio:
                    self.carry_audio = audio[-CARRY_AUDIO_BYTES:]
                carry = [*earlier, user_text] if user_text else earlier
                while carry and sum(len(part) + 1 for part in carry) > CARRY_TEXT_CHARS:
                    carry.pop(0)
                self.carry_text = carry
            if user_text and produced and not self.closed:
                answer = " ".join(produced)
                if not completed:
                    answer += " [Interrupted or incomplete; delivery not confirmed.]"
                self.history.extend(
                    [
                        {"role": "user", "content": " ".join([*earlier, user_text])},
                        {"role": "assistant", "content": answer},
                    ]
                )
                self.history = self.history[-12:]
                if not self.closed:
                    await self.event(
                        "transcript", role="assistant", text=" ".join(produced), complete=completed
                    )
            if generation == self.generation and not self.closed:
                await self.event("response_state", state="idle")

    async def close(self):
        self.closed = True
        await self.interrupt("end")
        self.history.clear()
        self.carry_text.clear()
        self.carry_audio = b""
