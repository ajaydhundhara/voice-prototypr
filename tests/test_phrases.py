from contextlib import aclosing

from voice_plane.contracts import PCM
from voice_plane.phrases import CachedPhrases


class CountingTTS:
    def __init__(self):
        self.calls = []

    async def stream(self, text):
        self.calls.append(text)
        for value in (1, 2, 3):
            yield PCM(bytes([value, 0]) * 2400, 24000)  # 100 ms per chunk


async def collect(stream):
    return b"".join([chunk.data async for chunk in stream])


async def test_second_request_replays_identical_audio_without_synthesis(tmp_path):
    tts = CountingTTS()
    phrases = CachedPhrases(tts, tmp_path, "model|voice|v1")
    first = await collect(phrases.stream("नमस्ते।"))
    second = await collect(phrases.stream("नमस्ते।"))
    assert first == second and tts.calls == ["नमस्ते।"]


async def test_identity_change_rerenders(tmp_path):
    tts = CountingTTS()
    await collect(CachedPhrases(tts, tmp_path, "voice-a").stream("नमस्ते।"))
    await collect(CachedPhrases(tts, tmp_path, "voice-b").stream("नमस्ते।"))
    assert len(tts.calls) == 2


async def test_interrupted_phrase_is_not_cached(tmp_path):
    tts = CountingTTS()
    phrases = CachedPhrases(tts, tmp_path, "id")
    async with aclosing(phrases.stream("नमस्ते।")) as stream:
        async for _ in stream:
            break  # barge-in after the first chunk
    assert not list(tmp_path.iterdir())
    await collect(phrases.stream("नमस्ते।"))
    assert len(tts.calls) == 2
