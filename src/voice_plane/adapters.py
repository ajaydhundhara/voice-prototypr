"""Providers for the local model servers and hosted LLM. Never log payloads or raw errors."""

import asyncio
import base64
import io
import json
import math
import struct
import time
import wave
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from urllib.parse import urlparse

import httpx

from .config import Settings
from .contracts import PCM, Transcript

PROMPT = (
    "You are an AI voice assistant in a technical audio demo. Speak natural, concise Hinglish "
    "matching the user's language, written in Devanagari script with acronyms in Latin letters. "
    "You have no business tools and cannot make bookings or send "
    "messages. Never claim otherwise. Answer in at most two short complete sentences, 80 words "
    "total. Plain spoken text only, no markdown. Do not invent a transcript or unheard details."
)
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
ASR_PROMPT = (
    "Transcribe the audio exactly, preserving Hindi and English. Return only the transcript."
)


def wav_bytes(pcm: bytes, rate: int = 16000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    return out.getvalue()


def usage_fields(payload: dict) -> dict:
    """Token counts and server timings from an OpenAI-compatible response or final stream chunk.

    Counts only, never content. Local mlx servers add `timings`; hosted providers may not."""
    usage = payload.get("usage") or {}
    timings = payload.get("timings") or {}
    fields = {
        "prompt_tokens": usage.get("prompt_tokens"),
        "cached_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "prompt_ms": timings.get("prompt_ms"),
        "tokens_per_s": timings.get("predicted_per_second"),
        "peak_memory_gb": timings.get("peak_memory"),
    }
    return {key: value for key, value in fields.items() if value is not None}


def extract_text(payload: object) -> str:
    if isinstance(payload, str):
        return payload.strip()
    if not isinstance(payload, dict):
        return ""
    for key in ("text", "transcript", "output_text"):
        if isinstance(payload.get(key), str):
            return payload[key].strip()
    choices = payload.get("choices", [])
    content = choices[0].get("message", {}).get("content", "") if choices else ""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict)).strip()
    return ""


class Gemma:
    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient,
        on_usage: Callable[[dict], None] | None = None,
    ):
        """`on_usage` receives token counts for each transcription (call records)."""
        self.s, self.client, self.on_usage = settings, client, on_usage

    async def transcribe(self, audio: bytes) -> Transcript:
        payload = {
            "model": self.s.gemma_model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": ASR_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": ASR_PROMPT},
                        {
                            "type": "input_audio",
                            "input_audio": {
                                "data": base64.b64encode(wav_bytes(audio)).decode(),
                                "format": "wav",
                            },
                        },
                    ],
                },
            ],
        }
        async with asyncio.timeout(15):
            response = await self.client.post(self.s.gemma_url, json=payload)
            response.raise_for_status()
            body = response.json()
            text = extract_text(body)
        if self.on_usage and isinstance(body, dict):
            self.on_usage({"purpose": "asr", "audio_ms": len(audio) / 32, **usage_fields(body)})
        if not text or len(text) > 12000:
            raise ValueError("empty_or_oversized_transcript")
        return Transcript(text)

    async def warm(self) -> None:
        """Run one tiny transcription so the model is resident before the caller's first turn.

        An idle local server's weights get paged out under memory pressure; the first request
        then took over 20 s on an M4 Air, past the turn's recognition timeout. Best effort.
        """
        with suppress(Exception):
            await self.transcribe(b"\x00\x00" * 8000)


class HostedLLM:
    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient,
        system_prompt: str = PROMPT,
        on_usage: Callable[[dict], None] | None = None,
    ):
        """`on_usage` receives token counts per request (call records); only then are streams
        asked to report usage, so providers without `stream_options` are unaffected."""
        self.s, self.client, self.system_prompt = settings, client, system_prompt
        self.on_usage = on_usage
        self.requests = 0
        self.tasks: set[asyncio.Task] = set()

    async def warm(self) -> None:
        """Prefill the system prompt so the first caller turn skips reading it.

        Local servers cache the shared prompt prefix; hosted ones ignore the request. Best effort.
        """
        try:
            response = await self.client.post(
                self.s.llm_url,
                headers={"Authorization": f"Bearer {self.s.llm_api_key}"},
                json={
                    "model": self.s.llm_model,
                    "max_tokens": 1,
                    "messages": [
                        {"role": "system", "content": self.system_prompt},
                        {"role": "user", "content": "."},
                    ],
                },
                timeout=httpx.Timeout(60, connect=5),
            )
            response.raise_for_status()
            if self.on_usage:
                self.on_usage({"purpose": "warm", "messages": 2, **usage_fields(response.json())})
        except (httpx.HTTPError, ValueError):
            pass

    async def stream(self, history: list[dict[str, str]]) -> AsyncIterator[str]:
        self.requests += 1
        request, messages = self.requests, len(history) + 1
        reported, streamed, outcome = False, 0, "error"
        try:
            async with self.client.stream(
                "POST",
                self.s.llm_url,
                headers={"Authorization": f"Bearer {self.s.llm_api_key}"},
                json={
                    "model": self.s.llm_model,
                    "stream": True,
                    "max_tokens": 400,  # the pitch runs up to four Devanagari sentences
                    "messages": [{"role": "system", "content": self.system_prompt}, *history],
                    **({"stream_options": {"include_usage": True}} if self.on_usage else {}),
                },
                timeout=httpx.Timeout(15, connect=5),
            ) as response:
                response.raise_for_status()
                finish = None
                async for line in response.aiter_lines():
                    if len(line) > 65536:
                        raise ValueError("llm_event_too_large")
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        outcome = "complete"
                        return
                    event = json.loads(data)
                    if self.on_usage and event.get("usage"):
                        reported = True
                        self.on_usage(
                            {
                                "purpose": "reply",
                                "request": request,
                                "messages": messages,
                                **usage_fields(event),
                            }
                        )
                    choices = event.get("choices", [])
                    if choices:
                        content = choices[0].get("delta", {}).get("content")
                        if content:
                            streamed += len(content)
                            yield content
                        finish = choices[0].get("finish_reason") or finish
                        # A cut-off reply must not have its last fragment spoken as complete.
                        if finish == "length":
                            raise ValueError("llm_truncated")
                if finish != "stop":
                    raise ValueError("llm_stream_incomplete")
                outcome = "complete"
        except (GeneratorExit, asyncio.CancelledError):
            # The speech gate stopped reading after its sentence limit, or the caller interrupted.
            outcome = "closed_early"
            raise
        finally:
            if self.on_usage and not reported:
                self.on_usage(
                    {
                        "purpose": "reply",
                        "request": request,
                        "messages": messages,
                        "stream": outcome,
                        "streamed_chars": streamed,
                    }
                )
                if urlparse(self.s.llm_url).hostname in LOCAL_HOSTS:
                    task = asyncio.create_task(self._count(request, history))
                    self.tasks.add(task)
                    task.add_done_callback(self.tasks.discard)

    async def _count(self, request: int, history: list[dict[str, str]]):
        """Prompt size of a reply whose stream ended before the server reported usage (it does
        so only at the end): the same messages with one output token, served almost entirely
        from a local server's prompt cache (about 0.3 s). Call records only."""
        with suppress(Exception):
            response = await self.client.post(
                self.s.llm_url,
                headers={"Authorization": f"Bearer {self.s.llm_api_key}"},
                json={
                    "model": self.s.llm_model,
                    "max_tokens": 1,
                    "messages": [{"role": "system", "content": self.system_prompt}, *history],
                },
                timeout=httpx.Timeout(15, connect=5),
            )
            response.raise_for_status()
            fields = usage_fields(response.json())
            keep = {k: fields[k] for k in ("prompt_tokens", "cached_tokens") if k in fields}
            self.on_usage({"purpose": "prompt_count", "request": request, **keep})


def decode_audio(event: dict) -> PCM:
    raw = base64.b64decode(event["audio"], validate=True)
    rate = int(event["sample_rate_hz"])
    encoding = event.get("audio_encoding", "").lower()
    if event.get("content_type") == "audio/wav" or raw.startswith(b"RIFF"):
        with wave.open(io.BytesIO(raw), "rb") as wav:
            if wav.getnchannels() != 1 or wav.getsampwidth() != 2 or wav.getframerate() != rate:
                raise ValueError("unsupported_wav_format")
            raw = wav.readframes(wav.getnframes())
    elif encoding not in {"linear16", "pcm_s16le", "s16le"}:
        raise ValueError("unsupported_pcm_encoding")
    if rate not in {16000, 22050, 24000, 32000, 44100, 48000} or len(raw) % 2:
        raise ValueError("invalid_pcm")
    # Provider chunk size does not affect buffering: Qwen re-frames output into 20 ms frames
    # behind a one-frame queue, so large chunks are accepted.
    return PCM(raw, rate)


class Qwen:
    """Streams from the local TTS server (`voice_plane.tts_server`), one request at a time.

    On barge-in, or when a response carries undecodable audio, the connection is closed at the
    next event; the server stops synthesis on disconnect and serializes requests itself, so the
    next reply does not wait for the abandoned one. Failures where the request is known to have
    ended (HTTP error status, provider error event, `done` received, or our own disconnect)
    fail only that request. A stall, dropped connection, or missing `done` poisons this adapter
    because the server's state is unknown.
    """

    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.s, self.client = settings, client
        self.lock = asyncio.Lock()
        self.tasks: set[asyncio.Task] = set()
        self.poisoned = False
        self.last_cancel_completion_ms: float | None = None

    async def stream(self, text: str) -> AsyncIterator[PCM]:
        if self.poisoned:
            raise RuntimeError("tts_restart_required")
        queue: asyncio.Queue = asyncio.Queue(maxsize=1)
        detached = asyncio.Event()
        task = asyncio.create_task(self._produce(text, queue, detached))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        try:
            while True:
                item = await queue.get()
                if item is None:
                    return
                if isinstance(item, Exception):
                    raise item
                yield item
        finally:
            detached.set()

    async def _produce(self, text: str, queue: asyncio.Queue, detached: asyncio.Event):
        cancel_at = None

        async def put(item):
            nonlocal cancel_at
            if detached.is_set():
                cancel_at = cancel_at or time.perf_counter()
                return
            write = asyncio.create_task(queue.put(item))
            stop = asyncio.create_task(detached.wait())
            try:
                await asyncio.wait({write, stop}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for t in (write, stop):
                    if not t.done():
                        t.cancel()
                await asyncio.gather(write, stop, return_exceptions=True)

        failure = None

        async def fail(code: str):
            # Fails only this request; reported once to the consumer.
            nonlocal failure
            if not failure:
                failure = code
                await put(RuntimeError(code))

        async with self.lock:
            try:
                if detached.is_set():
                    return
                if self.poisoned:
                    raise RuntimeError("tts_restart_required")
                async with (
                    asyncio.timeout(90),
                    self.client.stream(
                        "POST",
                        self.s.qwen_url,
                        json={
                            "model": self.s.qwen_model,
                            "voice": self.s.qwen_voice,
                            "input": text,
                            "stream": True,
                            "streaming_interval": 0.25,
                        },
                        timeout=httpx.Timeout(10, connect=5),
                    ) as response,
                ):
                    if response.is_error:
                        # Upstream answered with a status; no inference is left running.
                        await fail("tts_http_error")
                        return
                    lines = response.aiter_lines()
                    done = stopped = False
                    got_audio = False
                    deadline = time.monotonic() + 10
                    while True:
                        if detached.is_set() or failure:
                            # Closing the connection stops synthesis on the server.
                            cancel_at = cancel_at or time.perf_counter()
                            stopped = True
                            break
                        # Heartbeats/metadata do not reset the audio-stall deadline.
                        async with asyncio.timeout(max(0, deadline - time.monotonic())):
                            try:
                                line = await anext(lines)
                            except StopAsyncIteration:
                                break
                        if not line:
                            continue
                        try:
                            event = json.loads(line) if len(line) <= 4_000_000 else None
                        except ValueError:
                            event = None
                        if not isinstance(event, dict):
                            await fail("tts_invalid_event")
                            continue
                        if event.get("event") == "done":
                            done = True
                            break
                        if event.get("event") == "error":
                            await fail("tts_provider_error")
                            done = True  # the provider ended this request
                            break
                        if not event.get("audio"):
                            continue
                        deadline = time.monotonic() + 10
                        try:
                            chunk = decode_audio(event)
                        except (ValueError, KeyError, TypeError, wave.Error):
                            await fail("tts_invalid_audio")
                            continue
                        if chunk.data:
                            got_audio = True
                            # 20ms frames and a one-frame queue bound playable output.
                            size = chunk.sample_rate // 50 * 2
                            for offset in range(0, len(chunk.data), size):
                                await put(
                                    PCM(chunk.data[offset : offset + size], chunk.sample_rate)
                                )
                    if not (done or stopped):
                        raise ValueError("tts_incomplete_stream")
                    if done and not got_audio:
                        await fail("tts_no_audio")
            except Exception:
                self.poisoned = True
                await put(RuntimeError("tts_unavailable_restart_worker"))
            finally:
                if cancel_at:
                    self.last_cancel_completion_ms = (time.perf_counter() - cancel_at) * 1000
                await put(None)

    async def warm(self) -> None:
        """Synthesize one short word and discard it, so the first reply does not wait for an idle
        server's weights to page back in. Bypasses `stream`: a failed warm-up must not poison
        the adapter. Best effort."""
        with suppress(Exception):
            async with self.client.stream(
                "POST",
                self.s.qwen_url,
                json={
                    "model": self.s.qwen_model,
                    "voice": self.s.qwen_voice,
                    "input": "जी।",
                    "stream": True,
                },
                timeout=httpx.Timeout(60, connect=5),
            ) as response:
                async for _ in response.aiter_lines():
                    pass

    async def close(self):
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)


class FakeASR:
    async def transcribe(self, audio: bytes) -> Transcript:
        if not audio:
            raise ValueError("empty_audio")
        return Transcript("Namaste, mujhe Hinglish mein jawab dijiye.")


class FakeLLM:
    async def stream(self, history: list[dict[str, str]]) -> AsyncIterator[str]:
        for part in ("Namaste, main AI assistant hoon. ", "Aapki baat samajh aayi."):
            await asyncio.sleep(0)
            yield part


class FakeTTS:
    async def stream(self, text: str) -> AsyncIterator[PCM]:
        # Deliberately a quiet tone, not a simulated speech-quality result.
        for _ in range(10):
            yield PCM(
                b"".join(
                    struct.pack("<h", int(1000 * math.sin(i * 2 * math.pi * 440 / 24000)))
                    for i in range(480)
                ),
                24000,
            )
            await asyncio.sleep(0)
