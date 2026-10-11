"""Disk cache for fixed lines (disclosure, clarifications): identical audio on every call, no
synthesis delay. Only operator-written phrases are cached, never caller speech or model replies.
"""

import hashlib
import os
import tempfile
import wave
from collections.abc import AsyncIterator
from pathlib import Path

from .contracts import PCM, Synthesizer

CHUNK_SECONDS = 0.1


class CachedPhrases:
    def __init__(self, tts: Synthesizer, directory: Path, identity: str):
        """`identity` must change whenever the audio would: model, voice recording, sampling."""
        self.tts, self.directory, self.identity = tts, directory, identity

    def path(self, text: str) -> Path:
        key = hashlib.sha256(f"{self.identity}\n{text}".encode()).hexdigest()
        return self.directory / f"{key}.wav"

    async def stream(self, text: str) -> AsyncIterator[PCM]:
        path = self.path(text)
        if path.is_file():
            with wave.open(str(path), "rb") as audio:
                rate = audio.getframerate()
                frames = audio.readframes(audio.getnframes())
            step = int(rate * CHUNK_SECONDS) * 2
            for start in range(0, len(frames), step):
                yield PCM(frames[start : start + step], rate)
            return
        chunks: list[PCM] = []
        async for chunk in self.tts.stream(text):
            chunks.append(chunk)
            yield chunk
        # Reached only when synthesis finished; an interrupted phrase is never stored.
        if chunks and len({c.sample_rate for c in chunks}) == 1:
            self._store(path, chunks)

    def _store(self, path: Path, chunks: list[PCM]):
        self.directory.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=self.directory, suffix=".tmp")
        with os.fdopen(handle, "wb") as raw, wave.open(raw, "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(chunks[0].sample_rate)
            audio.writeframes(b"".join(c.data for c in chunks))
        os.replace(temporary, path)
