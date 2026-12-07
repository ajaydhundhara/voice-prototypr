import asyncio
import time

import pytest

from voice_plane import engine as engine_module
from voice_plane.adapters import FakeASR, FakeLLM, FakeTTS
from voice_plane.contracts import PCM, ScriptEnd, Transcript
from voice_plane.engine import HISTORY_KEPT, HISTORY_MESSAGES, Engine, split_sentences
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


async def test_fake_audio_conversation_is_ordered_and_keeps_its_history():
    engine, playback, events = setup()
    for _ in range(8):
        await engine.submit(audio=b"\x00\x00")
        await engine.task
    # Eight exchanges are well inside the window, so nothing was trimmed and every request
    # extended the one before it, which is what keeps the server's prompt cache warm.
    assert len(engine.history) == 16
    assert len(playback.frames) == 20
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    assert all(
        set(("session", "turn", "generation", "sequence", "type")) <= e.keys() for e in events
    )
    assert len([e for e in events if e["type"] == "transcript" and e["role"] == "user"]) == 8
    await engine.close()
    assert not engine.history and not playback.frames


async def test_history_is_trimmed_in_one_block_so_the_prompt_cache_survives():
    """Trimming changes the prompt prefix, and the server only reuses a prefix the next
    request extends: a trim costs a full prefill, so it must be rare, not once per turn."""
    engine, _, _ = setup()
    lengths = []
    for _ in range(40):
        await engine.submit(audio=b"\x00\x00")
        await engine.task
        lengths.append(len(engine.history))
    assert max(lengths) <= HISTORY_MESSAGES + 2
    # The history shrinks once in forty turns, not on every turn past the window.
    trims = [after for before, after in zip(lengths, lengths[1:], strict=False) if after < before]
    assert len(trims) == 1 and trims[0] == HISTORY_KEPT
    await engine.close()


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


async def test_pronunciation_applies_to_synthesis_only_and_fixed_lines_use_phrases():
    spoken, fixed = [], []

    class RecordingTTS:
        def __init__(self, sink):
            self.sink = sink

        async def stream(self, text):
            self.sink.append(text)
            yield PCM(b"\x00\x00" * 480, 24000)

    class PriceLLM:
        async def stream(self, history):
            yield "3.5 BHK ka price 3 crore hai."

    events = []

    async def emit(event):
        events.append(event)

    engine = Engine(
        "session",
        FakeASR(),
        PriceLLM(),
        RecordingTTS(spoken),
        HarnessValidator(),
        Playback(),
        emit,
        pronounce=lambda text: text.replace("3.5", "साढ़े तीन"),
        phrases=RecordingTTS(fixed),
    )
    await engine.say("नमस्ते। आप हिंदी या इंग्लिश में बात कर सकते हैं।")
    await engine.task
    await engine.submit(text="price?")
    await engine.task
    assert fixed == ["नमस्ते।", "आप हिंदी या इंग्लिश में बात कर सकते हैं।"]
    assert spoken == ["साढ़े तीन BHK ka price 3 crore hai."]
    reply = [e["text"] for e in events if e["type"] == "transcript" and e["role"] == "assistant"]
    assert reply == ["3.5 BHK ka price 3 crore hai."]  # the transcript keeps the original


async def test_script_end_line_finishes_the_call_and_requests_its_action():
    closing = "मैं आपको ब्रोशर भेज रही हूं। सेल्स टीम जल्द संपर्क करेगी।"
    end = ScriptEnd(closing, "BROCHURE_SENT", "send_brochure")
    ended, events = [], []

    class Replies:
        def __init__(self, text):
            self.text = text

        async def stream(self, history):
            yield self.text

    async def emit(event):
        events.append(event)

    def engine(text):
        return Engine(
            "session",
            FakeASR(),
            Replies(text),
            FakeTTS(),
            HarnessValidator(),
            Playback(),
            emit,
            ends=(end,),
            on_end=lambda reason: ended.append(reason),
        )

    answer = engine("इसमें साढ़े तीन BHK हैं। और कोई सवाल?")
    await answer.submit(text="kaun se flats hain")
    await answer.task
    assert not ended
    # The reply model's punctuation and spacing may differ from the script.
    finished = engine("मैं आपको ब्रोशर भेज रही हूं। सेल्स टीम  जल्द संपर्क करेगी!")
    await finished.submit(text="bas itna hi")
    await finished.task
    assert ended == ["script_complete"]
    assert [e["action"] for e in events if e["type"] == "action_requested"] == ["send_brochure"]
    assert [e["outcome"] for e in events if e["type"] == "call_ended"] == ["BROCHURE_SENT"]


async def test_a_scripted_line_is_spoken_in_the_operators_wording_from_the_cache():
    """The reply model reproduces a script line loosely; the caller hears the script."""
    line = "शुक्रिया। Grandstand एक planned project है।"
    spoken, cached = [], []

    class Replies:
        async def stream(self, history):
            yield "शुक्रिया।  Grandstand एक planned project है!"

    class Phrases:
        async def stream(self, text):
            cached.append(text)
            yield PCM(b"\x00\x00", 24000)

    class Recording(FakeTTS):
        async def stream(self, text):
            spoken.append(text)
            async for chunk in super().stream(text):
                yield chunk

    async def emit(event):
        pass

    engine = Engine(
        "session",
        FakeASR(),
        Replies(),
        Recording(),
        HarnessValidator(),
        Playback(),
        emit,
        phrases=Phrases(),
        script_lines=(line,),
    )
    await engine.submit(text="haan boliye")
    await engine.task
    # Both sentences came from the cache in the operator's wording, and the TTS was never used.
    assert cached == ["शुक्रिया।", "Grandstand एक planned project है।"]
    assert spoken == []


async def test_opening_is_the_first_assistant_turn_the_reply_model_sees():
    seen = []

    class RecordingLLM:
        async def stream(self, history):
            seen.append(list(history))
            yield "जी बिल्कुल।"

    engine, _, _ = setup(llm=RecordingLLM())
    await engine.open("नमस्ते जी, मैं प्रिया बोल रही हूं।")
    await engine.task
    await engine.submit(text="हां जी बताइए")
    await engine.task
    assert seen[0] == [
        {"role": "assistant", "content": "नमस्ते जी, मैं प्रिया बोल रही हूं।"},
        {"role": "user", "content": "हां जी बताइए"},
    ]


def chunk(seconds: float) -> PCM:
    return PCM(b"\x00\x00" * int(24000 * seconds), 24000)


async def test_first_sentence_is_held_until_its_prebuffer_is_ready_while_the_model_writes():
    release, model_done = asyncio.Event(), asyncio.Event()
    produced = asyncio.Queue()

    class SlowTTS:
        async def stream(self, text):
            for _ in range(5):
                await release.wait()
                release.clear()
                await produced.put(None)
                yield chunk(0.1)

    class WritingLLM:
        async def stream(self, history):
            yield "पहला वाक्य। "
            await model_done.wait()
            yield "दूसरा वाक्य।"

    engine, playback, events = setup(llm=WritingLLM(), tts=SlowTTS())
    engine.prebuffer_s = 0.25
    await engine.submit(text="बताइए")
    for count in (1, 2):
        release.set()
        await produced.get()
        await asyncio.sleep(0)
        assert playback.frames == [], f"played after {count} of 3 buffered chunks"
    release.set()
    await produced.get()
    for _ in range(20):
        await asyncio.sleep(0)
    assert len(playback.frames) == 3
    assert [e["state"] for e in events if e["type"] == "response_state"][-1] == "speaking"
    await engine.close()


async def test_prebuffer_applies_only_while_the_reply_model_is_still_writing():
    engine, _, _ = setup(llm=FakeLLM())
    engine.prebuffer_s = 0.5
    seen = []
    speak = engine._speak

    async def spy(generation, text, on_audio=None, fixed=False, prebuffer_s=0.0):
        seen.append(prebuffer_s)
        await speak(generation, text, on_audio, fixed, prebuffer_s)

    engine._speak = spy
    await engine.submit(text="बताइए")
    await engine.task
    # FakeLLM has finished both sentences once the second one is spoken.
    assert seen[0] == 0.5 and seen[-1] == 0.0


async def test_a_sentence_shorter_than_the_prebuffer_still_plays_in_full():
    class ShortTTS:
        async def stream(self, text):
            yield chunk(0.1)
            yield chunk(0.1)

    engine, playback, events = setup(tts=ShortTTS())
    await engine._speak(engine.generation, "जी।", prebuffer_s=1.0)
    assert len(playback.frames) == 2
    assert any(e.get("name") == "first_tts_chunk_ms" for e in events)


async def test_audio_arriving_after_playback_ran_dry_is_recorded_as_a_stall():
    class StallingTTS:
        async def stream(self, text):
            yield chunk(0.01)
            await asyncio.sleep(0.12)  # the next audio arrives about 110 ms after the last ran out
            yield chunk(0.01)

    engine, _, events = setup(tts=StallingTTS())
    await engine._speak(engine.generation, "जी।")
    stall = [e for e in events if e.get("name") == "playback_stall_ms"]
    assert len(stall) == 1 and stall[0]["count"] == 1
    assert 80 <= stall[0]["value"] <= 300


def quiet_engine(silence_s=0.03, **kwargs):
    """An engine whose caller-silence wait is short enough to run in a test."""
    events, ended = [], []

    async def emit(event):
        events.append(event)

    engine = Engine(
        "session",
        FakeASR(),
        kwargs.pop("llm", None) or FakeLLM(),
        FakeTTS(),
        HarnessValidator(),
        Playback(),
        emit,
        on_end=ended.append,
        silence_s=silence_s,
        silence_lines=("क्या मेरी आवाज़ आ रही है?", "धन्यवाद जी। फिर बात करेंगे।"),
        **kwargs,
    )
    return engine, events, ended


def silences(events):
    return [e["count"] for e in events if e["type"] == "silence"]


async def until(condition):
    """Poll for a condition the engine reaches on its own timers."""
    async with asyncio.timeout(1):
        while not condition():  # noqa: ASYNC110 - the engine exposes no event to wait on
            await asyncio.sleep(0.002)


async def finished(engine):
    """Wait for whatever the engine is speaking to finish."""
    if engine.task:
        await engine.task


def spoken_lines(events):
    return [e["text"] for e in events if e["type"] == "segment_emitted"]


async def test_a_silent_caller_is_nudged_then_the_call_ends_as_no_response():
    engine, events, ended = quiet_engine()
    await engine.open("नमस्ते जी।")
    await until(lambda: silences(events) == [1])
    await finished(engine)
    assert spoken_lines(events) == ["नमस्ते जी।", "क्या मेरी आवाज़ आ रही है?"]
    assert not ended
    await until(lambda: ended)
    assert spoken_lines(events)[2:] == ["धन्यवाद जी।", "फिर बात करेंगे।"]
    assert ended == ["caller_silent"]
    assert [e["outcome"] for e in events if e["type"] == "call_ended"] == ["NO_RESPONSE"]
    # The reply model is told what was said: the lines join the opening turn, keeping the
    # roles alternating.
    assert engine.history == [
        {
            "role": "assistant",
            "content": "नमस्ते जी। क्या मेरी आवाज़ आ रही है? धन्यवाद जी। फिर बात करेंगे।",
        }
    ]
    # Nothing follows the goodbye.
    await asyncio.sleep(0.1)
    assert silences(events) == [1, 2]
    await engine.close()


async def test_caller_speech_stops_the_wait_and_a_completed_turn_resets_the_count():
    engine, events, ended = quiet_engine()
    await engine.open("नमस्ते जी।")
    await finished(engine)
    engine.caller_started()  # the caller is talking, however long it takes
    await asyncio.sleep(0.1)
    assert silences(events) == []
    await engine.submit(audio=b"\x00\x00")
    await until(lambda: silences(events) == [1])  # one silence after the reply: the nudge
    await finished(engine)
    await engine.submit(audio=b"\x00\x00")  # the caller answered, so the count restarts
    await until(lambda: len(silences(events)) == 2)
    assert silences(events) == [1, 1]
    await engine.close()
    assert not ended


async def test_a_backchannel_does_not_count_as_a_turn_but_restarts_the_wait():
    engine, events, ended = quiet_engine(silence_s=0.1)
    await engine.open("नमस्ते जी।")
    await finished(engine)
    started = time.monotonic()
    await asyncio.sleep(0.06)
    engine.caller_started()
    engine.caller_stopped()  # "हम्म", too short to answer
    await until(lambda: silences(events) == [1])
    # The wait ran from the backchannel, not from the end of the opening.
    assert time.monotonic() - started >= 0.15
    await engine.close()


async def test_no_nudge_while_the_callers_audio_is_lost_or_after_a_closing_line():
    engine, events, ended = quiet_engine()
    await engine.open("नमस्ते जी।")
    await finished(engine)
    engine.pause_silence()
    await engine.interrupt("connection_lost")
    await asyncio.sleep(0.1)
    assert silences(events) == []
    await engine.close()

    closing = "ठीक है जी, धन्यवाद।"

    class Closing:
        async def stream(self, history):
            yield closing

    end = ScriptEnd(closing, "NOT_INTERESTED")
    engine, events, ended = quiet_engine(llm=Closing(), ends=(end,))
    await engine.submit(text="nahi chahiye")
    await finished(engine)
    await asyncio.sleep(0.1)
    assert ended == ["script_complete"]
    assert silences(events) == []
    await engine.close()


async def test_caller_speech_over_the_goodbye_keeps_the_call_going():
    engine, events, ended = quiet_engine()
    await engine.open("नमस्ते जी।")
    await until(lambda: silences(events) == [1])
    await finished(engine)
    engine.playback.hold = asyncio.Event()  # playback stalls, so the goodbye keeps playing
    await until(lambda: engine.state == "speaking")
    assert silences(events) == [1, 2]
    engine.caller_started()
    await engine.interrupt()
    engine.playback.hold.set()
    await asyncio.sleep(0.1)
    assert not ended
    assert not [e for e in events if e["type"] == "call_ended"]
    await engine.close()


async def test_silence_handling_is_off_when_its_wait_is_zero():
    engine, events, ended = quiet_engine(silence_s=0)
    await engine.open("नमस्ते जी।")
    await finished(engine)
    await asyncio.sleep(0.1)
    assert spoken_lines(events) == ["नमस्ते जी।"]
    await engine.close()


OPENING = "नमस्ते जी, मैं प्रिया बोल रही हूं। क्या अभी एक मिनट बात हो सकती है?"


async def test_a_pickup_hello_neither_cuts_the_opening_nor_starts_a_turn():
    """Seen on a phone call: the caller's "Hello" on picking up ended as the opening began,
    started a turn, and cut the opening off after 0.3 s, so they never heard who was calling."""
    engine, events, ended = quiet_engine(silence_s=0)
    engine.expect_opening()
    engine.caller_started()  # "Hello", begun before the opening plays
    engine.playback.hold = asyncio.Event()
    await engine.open(OPENING)
    await until(lambda: engine.state == "speaking")
    await engine.interrupt()  # the endpointer's barge-in on that speech
    await engine.submit(audio=b"\x00\x00", speech_ended_at=time.time())
    engine.playback.hold.set()
    await finished(engine)
    assert spoken_lines(events) == split_sentences(OPENING)
    assert [e["reason"] for e in events if e["type"] == "speech_ignored"] == ["pickup_greeting"]
    assert not [e for e in events if e["type"] == "interrupted" and e["reason"] == "new_turn"]
    assert engine.turn == 0 and engine.history == [{"role": "assistant", "content": OPENING}]
    await engine.close()


async def test_an_answer_during_the_opening_is_answered_once_it_ends(monkeypatch):
    monkeypatch.setattr(engine_module, "PICKUP_GREETING_S", 0.02)
    seen = []

    class RecordingLLM:
        async def stream(self, history):
            seen.append(list(history))
            yield "शुक्रिया।"

    engine, events, ended = quiet_engine(silence_s=0, llm=RecordingLLM())
    engine.playback.hold = asyncio.Event()
    await engine.open(OPENING)
    await asyncio.sleep(0.05)  # well into the opening
    engine.caller_started()
    await engine.interrupt()
    await engine.submit(text="हां बोलिए")
    assert [e["type"] for e in events if e["type"].startswith("speech_")] == ["speech_deferred"]
    assert not seen
    engine.playback.hold.set()
    await until(lambda: seen)
    await finished(engine)
    assert spoken_lines(events) == [*split_sentences(OPENING), "शुक्रिया।"]
    assert seen[0] == [
        {"role": "assistant", "content": OPENING},
        {"role": "user", "content": "हां बोलिए"},
    ]
    await engine.close()


async def test_the_wait_for_a_silent_caller_starts_only_after_the_opening():
    engine, events, ended = quiet_engine(silence_s=0.03)
    engine.expect_opening()
    await asyncio.sleep(0.06)  # the phone is still connecting: no nudge before the opening
    assert silences(events) == []
    await engine.open(OPENING)
    await until(lambda: silences(events) == [1])
    assert spoken_lines(events)[:2] == split_sentences(OPENING)
    await engine.close()
