import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from contextlib import aclosing

from .contracts import (
    PCM,
    Conversation,
    Playback,
    Recognizer,
    ScriptEnd,
    SegmentValidator,
    Synthesizer,
)
from .speech import sentences

# Fixed lines are Devanagari: the local TTS misread Roman Hinglish ("Aap" as "A-app").
DISCLOSURE = "नमस्ते, मैं एक AI वॉइस असिस्टेंट हूं। आप हिंदी या इंग्लिश में बात कर सकते हैं।"
CLARIFY = "माफ़ कीजिए, आवाज़ समझ नहीं आई। कृपया एक बार फिर कहिए।"
SHORTER = "कृपया अपनी बात थोड़ी छोटी करके कहिए।"
# Dropping the oldest messages changes the prompt's prefix, and the local server's cache only
# reuses a prefix that the next request extends: a trim costs a full prefill, measured at 9.5 s
# against 0.24 s for an extension on a 5,000-token prompt. So the window is long enough that an
# ordinary call never trims, and a trim drops half of it at once rather than one turn per turn.
# The context limit is not the constraint: a call this long uses about 4% of it.
HISTORY_MESSAGES = 60
HISTORY_KEPT = 30
# Speech the caller continued before it was answered is carried into the next turn.
CARRY_AUDIO_BYTES = 20 * 16000 * 2  # 20 s of mono 16 kHz s16le
CARRY_TEXT_CHARS = 2000


def _letters(text: str) -> str:
    """Words only, for matching a spoken line regardless of spacing and punctuation."""
    return re.sub(r"[\W_]+", "", text)


def split_sentences(text: str) -> list[str]:
    """Split a fixed line into sentences, each ending in terminal punctuation."""
    parts = [part.strip() for part in re.split(r"(?<=[.!?।])\s+", text) if part.strip()]
    return [p if p[-1] in ".!?।" else p + "." for p in parts]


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
        pronounce: Callable[[str], str] = str,
        phrases: Synthesizer | None = None,
        script_lines: tuple[str, ...] = (),
        ends: tuple[ScriptEnd, ...] = (),
        on_end: Callable[[], None] | None = None,
        prebuffer_s: float = 0.0,
    ):
        """`pronounce` rewrites each sentence for synthesis only; `phrases` synthesizes fixed
        lines (opening, clarifications), typically from a cache. A completed reply that ends
        with the last sentence of an `ends` entry records that outcome, requests its action if
        it has one, and finishes the call through `on_end`.
        `script_lines` and the `ends` lines are the operator's own wording. When the reply model
        reproduces one of their sentences, it is spoken from the operator's text through the
        phrase cache instead of the model's copy, so punctuation drift cannot change the line
        and the audio needs no synthesis.
        `prebuffer_s` of a sentence's audio is gathered before it starts playing while the reply
        model is still writing: both models share the GPU, synthesis then runs slower than real
        time, and unbuffered playback ran dry mid-word."""
        self.session, self.asr, self.llm, self.tts = session, asr, llm, tts
        self.validator, self.playback, self.emit = validator, playback, emit
        self.pronounce, self.phrases = pronounce, phrases or tts
        self.end_marks = {_letters(split_sentences(e.line)[-1]): e for e in ends}
        self.script_sentences = {
            _letters(sentence): sentence
            for line in (*script_lines, *(e.line for e in ends))
            for sentence in split_sentences(line)
        }
        self.on_end = on_end
        self.prebuffer_s = prebuffer_s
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

    async def open(self, text: str):
        """Speak the call opening and record it as the assistant's first turn. Without it the
        reply model sees the caller's answer as the first message and opens the call again."""
        self.history = [{"role": "assistant", "content": text}]
        await self.say(text)

    async def _announcement(self, generation: int, text: str):
        try:
            for sentence in split_sentences(text):
                await self._speak(generation, sentence, fixed=True)
            if generation == self.generation:
                await self.event("response_state", state="idle")
        except asyncio.CancelledError:
            raise
        except Exception:
            await self.event("error", code="speech_unavailable")
            await self.event("response_state", state="idle")

    async def _speak(
        self,
        generation: int,
        text: str,
        on_audio=None,
        fixed: bool = False,
        prebuffer_s: float = 0.0,
    ):
        """`on_audio` runs once the segment's first audio frame reaches playback, after
        `prebuffer_s` seconds of it (or the whole segment, if shorter) have been synthesized."""
        if generation != self.generation or self.closed:
            return
        if not self.validator.allow(text):
            raise ValueError("segment_rejected")
        await self.event("segment", text=text)
        started = time.perf_counter()
        held: list[PCM] = []
        playing_since = audio_s = stall_s = 0.0
        stalls = 0

        async def play(chunks: list[PCM]):
            nonlocal playing_since, audio_s, stall_s, stalls
            if not playing_since:
                await self._audio_started(started, on_audio)
                playing_since = time.perf_counter()
            for chunk in chunks:
                # Audio written later than everything before it finishes playing is a gap the
                # caller hears; playback resumes from this chunk.
                late = time.perf_counter() - playing_since - audio_s
                if late > 0.03:
                    stall_s, stalls = stall_s + late, stalls + 1
                    playing_since += late
                await self.playback.write(chunk)
                audio_s += len(chunk.data) / (2 * chunk.sample_rate)

        if (scripted := self.script_sentences.get(_letters(text))) is not None:
            text, fixed = scripted, True
        synthesizer = self.phrases if fixed else self.tts
        async with aclosing(synthesizer.stream(self.pronounce(text))) as stream:
            async for chunk in stream:
                if generation != self.generation or self.closed:
                    return
                if not playing_since:
                    held.append(chunk)
                    if sum(len(c.data) / (2 * c.sample_rate) for c in held) < prebuffer_s:
                        continue
                    chunk, held = held, []
                    await play(chunk)
                else:
                    await play([chunk])
        if held and generation == self.generation and not self.closed:
            await play(held)  # a segment shorter than the prebuffer
        if not playing_since:
            if generation != self.generation or self.closed:
                return
            raise ValueError("empty_speech")
        await self.playback.drain()
        if stalls:
            await self.event("metric", name="playback_stall_ms", value=stall_s * 1000, count=stalls)
        if generation == self.generation:
            await self.event("segment_emitted", text=text)

    async def _audio_started(self, started: float, on_audio):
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
        if on_audio:
            on_audio()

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
                        await self._speak(generation, split_sentences(CLARIFY)[0], fixed=True)
                    return
            if generation != self.generation:
                return
            self.failures = 0
            user_text = text
            await self.event("transcript", role="user", text=text, confidence=None)
            prompt = " ".join([*earlier, text])
            queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=1)
            start = time.perf_counter()

            writing = True  # the reply model is still generating, competing for the GPU

            async def produce():
                nonlocal writing
                first = True
                messages = [*self.history, {"role": "user", "content": prompt}]
                try:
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
                finally:
                    writing = False
                await queue.put(None)

            async def consume():
                while (segment := await queue.get()) is not None:
                    # History records only what began playing, never rejected or unplayed text.
                    await self._speak(
                        generation,
                        segment,
                        lambda s=segment: produced.append(s),
                        prebuffer_s=self.prebuffer_s if writing else 0.0,
                    )

            async with asyncio.timeout(120), asyncio.TaskGroup() as group:
                group.create_task(produce())
                group.create_task(consume())
            if not produced:
                raise ValueError("no_complete_segment")
            completed = generation == self.generation
            end = self.end_marks.get(_letters(produced[-1])) if completed else None
            if end and self.on_end:
                if end.action:
                    # The line has been spoken, so the side effect it claims is now owed.
                    await self.event("action_requested", action=end.action)
                await self.event("call_ended", reason="script_complete", outcome=end.outcome)
                self.on_end()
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
                if len(self.history) > HISTORY_MESSAGES:
                    self.history = self.history[-HISTORY_KEPT:]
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
