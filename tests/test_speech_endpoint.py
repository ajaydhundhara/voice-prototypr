import pytest

from voice_plane.endpoint import Endpointer
from voice_plane.speech import HarnessValidator, sentences


async def chunks(parts):
    for part in parts:
        yield part


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Dr. Rao pays Rs. 1.5 crore. ठीक है।", ["Dr. Rao pays Rs. 1.5 crore.", "ठीक है।"]),
        ("Hello! How are you? Third sentence.", ["Hello!", "How are you?"]),
        # A normally finished reply is complete even without final punctuation.
        ("Unfinished fragment", ["Unfinished fragment."]),
        ("Haan ji, main madad kar sakti hoon", ["Haan ji, main madad kar sakti hoon."]),
        ("हाँ जी, बिल्कुल", ["हाँ जी, बिल्कुल।"]),
        ("Theek hai. Aur batayiye,", ["Theek hai.", "Aur batayiye."]),
        ("—", []),
        ("A. Sharma ji aayenge. Budget ek क. Theek", ["A. Sharma ji aayenge.", "Budget ek क."]),
        ("Mr. Sharma is here. Welcome.", ["Mr. Sharma is here.", "Welcome."]),
    ],
)
async def test_sentence_boundaries_even_across_character_chunks(text, expected):
    assert [s async for s in sentences(chunks(list(text)))] == expected


async def test_word_limit_never_synthesizes_a_truncated_sentence():
    text = " ".join(["word"] * 81) + "."
    assert [s async for s in sentences(chunks([text]))] == []


@pytest.mark.parametrize("text", ["", "fragment", "<script>.", "Visit https://example.com."])
def test_validator_rejects_nonspoken_segments(text):
    assert not HarnessValidator().allow(text)


def feed(endpoint, milliseconds, probability, agent_speaking=False):
    events = []
    for _ in range(milliseconds // 10):
        events += endpoint.feed(b"\x01\x00" * 160, probability, agent_speaking)
    return events


def test_vad_single_endpoint_pause_resume_and_preroll(settings):
    e = Endpointer(settings)
    assert not feed(e, 1000, 0)
    events = feed(e, 200, 1)
    assert [v.kind for v in events] == ["speech_started", "interrupt"]
    assert not feed(e, 400, 0)
    assert not feed(e, 200, 1)
    events = feed(e, 600, 0)
    assert [v.kind for v in events] == ["utterance"]
    assert len(events[0].audio) == (300 + 200 + 400 + 200 + 600) * 32
    assert events[0].silence_ms == 600


def test_short_noise_never_creates_turn_or_interrupt(settings):
    e = Endpointer(settings)
    assert not feed(e, 140, 1)
    assert not feed(e, 600, 0)


def test_oversized_audio_is_discarded_until_silence(settings):
    settings.vad_max_utterance_ms = 1000
    e = Endpointer(settings)
    events = feed(e, 5000, 1)
    assert [v.kind for v in events] == ["speech_started", "interrupt", "too_long"]
    assert len(e.audio) == 0
    assert [v.kind for v in feed(e, 600, 0)] == ["discarded"]
    assert [v.kind for v in feed(e, 200, 1)] == ["speech_started", "interrupt"]


def test_barge_in_requires_contiguous_speech(settings):
    e = Endpointer(settings)
    assert [v.kind for v in feed(e, 150, 1)] == ["speech_started"]
    feed(e, 10, 0)
    assert not feed(e, 190, 1)
    assert [v.kind for v in feed(e, 10, 1)] == ["interrupt"]


def test_short_speech_over_the_agent_is_a_backchannel_not_a_turn(settings):
    e = Endpointer(settings)
    assert [v.kind for v in feed(e, 500, 1, agent_speaking=True)] == ["speech_started"]
    events = feed(e, 600, 0, agent_speaking=True)
    assert [v.kind for v in events] == ["backchannel"]
    assert events[0].audio == b"" and events[0].speech_ms == 500


def test_backchannel_stays_ignored_when_the_agent_finishes_during_the_pause(settings):
    e = Endpointer(settings)
    feed(e, 400, 1, agent_speaking=True)
    feed(e, 200, 0, agent_speaking=True)
    assert [v.kind for v in feed(e, 400, 0)] == ["backchannel"]


def test_sustained_speech_over_the_agent_still_interrupts(settings):
    e = Endpointer(settings)
    events = feed(e, 700, 1, agent_speaking=True)
    assert [v.kind for v in events] == ["speech_started", "interrupt"]
    assert [v.kind for v in feed(e, 600, 0)] == ["utterance"]


def test_answer_that_outlasts_the_agent_is_a_turn(settings):
    # "हां जी" begun over the agent's last words is an answer once the agent has stopped.
    e = Endpointer(settings)
    assert [v.kind for v in feed(e, 300, 1, agent_speaking=True)] == ["speech_started"]
    assert [v.kind for v in feed(e, 200, 1)] == ["interrupt"]
    assert [v.kind for v in feed(e, 600, 0)] == ["utterance"]


def test_backchannel_threshold_needs_contiguous_speech(settings):
    e = Endpointer(settings)
    feed(e, 600, 1, agent_speaking=True)
    feed(e, 10, 0, agent_speaking=True)
    assert not feed(e, 600, 1, agent_speaking=True)
    assert [v.kind for v in feed(e, 100, 1, agent_speaking=True)] == ["interrupt"]


@pytest.mark.parametrize("backchannel_ms", [150, 2500])
def test_backchannel_threshold_must_sit_between_barge_in_and_two_seconds(settings, backchannel_ms):
    settings.vad_backchannel_ms = backchannel_ms
    assert "vad timing limits" in settings.missing()
    settings.vad_backchannel_ms = 700
    assert "vad timing limits" not in settings.missing()


@pytest.mark.parametrize("wait_ms, valid", [(0, True), (5000, True), (1000, False), (40000, False)])
def test_silence_wait_is_off_or_between_two_and_thirty_seconds(settings, wait_ms, valid):
    settings.silence_nudge_ms = wait_ms
    assert ("silence_nudge_ms (0, or 2000 to 30000)" not in settings.missing()) is valid
