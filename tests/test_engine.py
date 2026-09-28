import asyncio
import time

import pytest

from voice_plane.adapters import FakeASR, FakeLLM, FakeTTS
from voice_plane.contracts import PCM, Transcript
from voice_plane.engine import Engine
from voice_plane.speech import HarnessValidator


class Playback:
    def __init__(self):
        self.frames = []
        self.clears = 0
        self.hold = None

    async def write(self, chunk):
        if self.hold:
            await self.hold.wait()
        self.frames.append(chunk)

    async def drain(self):
        pass

    def clear(self):
        self.clears += 1
        self.frames.clear()


def setup(asr=None, llm=None, tts=None, validator=None):
    events = []

    async def emit(event):
        events.append(event)

    playback = Playback()
    engine = Engine(
        "session",
        asr or FakeASR(),
        llm or FakeLLM(),
        tts or FakeTTS(),
        validator or HarnessValidator(),
        playback,
        emit,
    )
    return engine, playback, events


async def test_fake_audio_conversation_is_ordered_and_keeps_six_exchanges():
    engine, playback, events = setup()
    for _ in range(8):
        await engine.submit(audio=b"\x00\x00")
        await engine.task
    assert len(engine.history) == 12
    assert len(playback.frames) == 20
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    assert all(
        set(("session", "turn", "generation", "sequence", "type")) <= e.keys() for e in events
    )
    assert len([e for e in events if e["type"] == "transcript" and e["role"] == "user"]) == 8
    await engine.close()
    assert not engine.history and not playback.frames


async def test_first_sentence_is_synthesized_before_model_finishes():
    reached = asyncio.Event()
    release = asyncio.Event()

    class SlowLLM:
        async def stream(self, history):
            yield "First sentence. "
            reached.set()
            await release.wait()
            yield "Second sentence."

    engine, playback, _ = setup(llm=SlowLLM())
    await engine.submit(text="hi")
    await reached.wait()
    for _ in range(100):
        if playback.frames:
            break
        await asyncio.sleep(0)
    assert playback.frames and not engine.task.done()
    release.set()
    await engine.task
    await engine.close()


@pytest.mark.parametrize("stage", ["asr", "llm", "tts", "playback"])
async def test_interruption_at_every_stage_clears_audio_and_does_not_replay(stage):
    entered = asyncio.Event()
    release = asyncio.Event()

    class BlockingASR:
        async def transcribe(self, audio):
            entered.set()
            await release.wait()
            return Transcript("old")

    class BlockingLLM:
        async def stream(self, history):
            entered.set()
            await release.wait()
            yield "Old answer."

    class BlockingTTS:
        async def stream(self, text):
            entered.set()
            await release.wait()
            yield PCM(b"\x00\x00", 24000)

    engine, playback, events = setup(
        asr=BlockingASR() if stage == "asr" else None,
        llm=BlockingLLM() if stage == "llm" else None,
        tts=BlockingTTS() if stage == "tts" else None,
    )
    if stage == "playback":
        playback.hold = release
        original = playback.write

        async def write(chunk):
            entered.set()
            await original(chunk)

        playback.write = write
    await engine.submit(audio=b"audio")
    await asyncio.wait_for(entered.wait(), 1)
    await engine.interrupt()
    sequence = engine.sequence
    release.set()
    await asyncio.sleep(0)
    assert not playback.frames
    assert engine.task is None
    assert not [e for e in events if e["sequence"] > sequence]
    await engine.close()


async def test_late_asr_result_from_cancellation_suppressing_provider_is_fenced():
    entered = asyncio.Event()

    class LateASR:
        async def transcribe(self, audio):
            entered.set()
            try:
                await asyncio.sleep(20)
            except asyncio.CancelledError:
                return Transcript("obsolete")

    engine, playback, events = setup(asr=LateASR())
    await engine.submit(audio=b"audio")
    await entered.wait()
    await engine.interrupt()
    assert not playback.frames
    assert not [e for e in events if e["type"] == "transcript"]
    await engine.close()


async def test_rejected_segment_never_reaches_synthesis():
    class Deny:
        def allow(self, text):
            return False

    engine, playback, events = setup(validator=Deny())
    await engine.submit(text="hello")
    await engine.task
    assert not playback.frames
    assert any(e.get("code") == "response_failed" for e in events)
    await engine.close()


async def test_recognition_failure_clarification_is_bounded():
    class Empty:
        async def transcribe(self, audio):
            return Transcript("")

    engine, _, events = setup(asr=Empty())
    for _ in range(4):
        await engine.submit(audio=b"x")
        await engine.task
    assert len([e for e in events if e["type"] == "segment"]) == 2
    assert not [e for e in events if e["type"] == "transcript"]
    await engine.close()


async def test_output_backpressure_bounds_model_sentence_queue():
    pulled = 0

    class Many:
        async def stream(self, history):
            nonlocal pulled
            for _ in range(100):
                pulled += 1
                yield "A sentence. "

    engine, playback, _ = setup(llm=Many())
    playback.hold = asyncio.Event()
    await engine.submit(text="hi")
    await asyncio.sleep(0.01)
    assert pulled <= 2
    await engine.close()


class EchoASR:
    async def transcribe(self, audio):
        return Transcript(audio.decode())


class RecordingLLM:
    def __init__(self):
        self.prompts = []
        self.hold = None

    async def stream(self, history):
        self.prompts.append(history[-1]["content"])
        if self.hold:
            await self.hold.wait()
        yield "Theek hai."


async def test_caller_continuing_before_reply_keeps_first_part_of_utterance():
    llm = RecordingLLM()
    llm.hold = asyncio.Event()
    engine, _, _ = setup(asr=EchoASR(), llm=llm)
    await engine.submit(audio=b"Mujhe 3BHK chahiye")
    for _ in range(100):
        if llm.prompts:
            break
        await asyncio.sleep(0)
    await engine.interrupt()  # caller resumed speaking after the endpointing pause
    llm.hold = None
    await engine.submit(audio=b"Sector 150 mein")
    await engine.task
    assert llm.prompts[-1] == "Mujhe 3BHK chahiye Sector 150 mein"
    assert engine.history[-2]["content"] == "Mujhe 3BHK chahiye Sector 150 mein"
    await engine.submit(audio=b"Aur kuch?")
    await engine.task
    assert llm.prompts[-1] == "Aur kuch?"  # carried text is used exactly once
    await engine.close()


async def test_speech_superseded_during_recognition_is_transcribed_with_next_utterance():
    entered = asyncio.Event()
    heard = []

    class SlowASR:
        async def transcribe(self, audio):
            heard.append(audio)
            if len(heard) == 1:
                entered.set()
                await asyncio.sleep(20)
            return Transcript("dono hisse")

    engine, _, _ = setup(asr=SlowASR())
    await engine.submit(audio=b"first-")
    await entered.wait()
    await engine.interrupt()
    await engine.submit(audio=b"second")
    await engine.task
    assert heard[-1] == b"first-second"
    assert engine.carry_audio == b"" and engine.carry_text == []
    await engine.close()


async def test_answered_or_interrupted_answer_is_not_carried():
    engine, playback, events = setup(asr=EchoASR())
    playback.hold = asyncio.Event()
    await engine.submit(audio=b"Price kya hai")
    for _ in range(100):
        if engine.state == "speaking":
            break
        await asyncio.sleep(0)
    assert engine.state == "speaking"
    await engine.interrupt()  # barge-in after the caller already heard part of a reply
    assert [e for e in events if e["type"] == "interrupted"][-1]["prior_state"] == "speaking"
    assert engine.carry_text == [] and engine.carry_audio == b""
    await engine.close()


async def test_turn_timing_reports_speech_end_to_first_audio_and_interrupt_state():
    engine, _, events = setup()
    await engine.submit(audio=b"x", speech_ended_at=time.time() - 0.6)
    await engine.task
    started = [e for e in events if e["type"] == "turn_started"]
    first = [e for e in events if e.get("name") == "speech_end_to_first_audio_ms"]
    assert len(started) == 1 and len(first) == 1  # once per turn, not per segment
    assert first[0]["value"] >= 600
    await engine.submit(audio=b"x")
    await engine.task
    assert len([e for e in events if e.get("name") == "speech_end_to_first_audio_ms"]) == 1
    interrupts = [e for e in events if e["type"] == "interrupted"]
    assert interrupts[-1]["prior_state"] == "idle"
    await engine.close()


async def test_only_segments_that_began_playing_are_recorded_as_said():
    class DenySecond:
        def allow(self, text):
            return not text.startswith("Aapki")

    engine, _, events = setup(validator=DenySecond())
    await engine.submit(text="hello")
    await engine.task
    answer = engine.history[-1]["content"]
    assert answer.startswith("Namaste, main AI assistant hoon.")
    assert "Aapki baat" not in answer and "[Interrupted or incomplete" in answer
    assistant = [e for e in events if e["type"] == "transcript" and e["role"] == "assistant"]
    assert assistant[-1]["text"] == "Namaste, main AI assistant hoon."
    await engine.close()
