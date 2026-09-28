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


def feed(endpoint, milliseconds, probability):
    events = []
    for _ in range(milliseconds // 10):
        events += endpoint.feed(b"\x01\x00" * 160, probability)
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
