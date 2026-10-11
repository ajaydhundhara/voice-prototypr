import asyncio
import json

import httpx
import numpy as np

from voice_plane.adapters import Qwen
from voice_plane.tts_server import create_app, pcm16

MODEL = "test-model"


class FakeEngine:
    def __init__(self, chunks=3):
        self.model_name, self.sample_rate = MODEL, 24000
        self.voices = {"asha": {}}
        self.ready = True
        self.thread = None
        self.chunks = chunks
        self.produced = 0
        self.closed = False

    def load(self):
        pass

    def generate(self, text, voice, interval):
        try:
            for _ in range(self.chunks):
                self.produced += 1
                yield pcm16(np.full(480, 0.1, dtype=np.float32))
        finally:
            self.closed = True


def test_pcm16_clips_and_encodes_little_endian():
    assert pcm16(np.array([0.0, 2.0, -2.0], dtype=np.float32)) == b"\x00\x00\xff\x7f\x01\x80"


async def test_adapter_and_server_agree_on_protocol(settings):
    engine = FakeEngine()
    settings.qwen_url = "http://tts/v1/audio/speech/stream"
    settings.qwen_model, settings.qwen_voice = MODEL, "asha"
    transport = httpx.ASGITransport(app=create_app(engine, startup_load=False))
    async with httpx.AsyncClient(transport=transport) as client:
        health = (await client.get("http://tts/health")).json()
        assert health == {"ok": True, "loaded_models": [MODEL], "voices": ["asha"]}
        tts = Qwen(settings, client)
        frames = [chunk async for chunk in tts.stream("Ji haan.")]
        await asyncio.gather(*tts.tasks)
    assert sum(len(f.data) for f in frames) == 3 * 480 * 2
    assert {f.sample_rate for f in frames} == {24000} and not tts.poisoned


async def test_unknown_voice_or_model_is_rejected_without_synthesis(settings):
    engine = FakeEngine()
    transport = httpx.ASGITransport(app=create_app(engine, startup_load=False))
    async with httpx.AsyncClient(transport=transport, base_url="http://tts") as client:
        url = "/v1/audio/speech/stream"
        body = {"model": MODEL, "voice": "nobody", "input": "Hi."}
        assert (await client.post(url, json=body)).status_code == 404
        body = {"model": "other", "voice": "asha", "input": "Hi."}
        assert (await client.post(url, json=body)).status_code == 404
    assert engine.produced == 0


async def test_client_disconnect_stops_synthesis():
    engine = FakeEngine(chunks=1000)
    app = create_app(engine, startup_load=False)
    first_body = asyncio.Event()
    sent: list[dict] = []
    request = json.dumps({"model": MODEL, "voice": "asha", "input": "Long reply."}).encode()
    delivered = False

    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": request, "more_body": False}
        await first_body.wait()
        return {"type": "http.disconnect"}  # caller barged in

    async def send(message):
        sent.append(message)
        if message["type"] == "http.response.body" and message.get("body"):
            first_body.set()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "path": "/v1/audio/speech/stream",
        "raw_path": b"/v1/audio/speech/stream",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json")],
        "client": ("127.0.0.1", 1),
        "server": ("127.0.0.1", 8881),
        "scheme": "http",
    }
    await asyncio.wait_for(app(scope, receive, send), 5)
    assert engine.closed and engine.produced < 10


def test_synthesis_is_deterministic_by_default(tmp_path):
    from voice_plane.tts_server import MlxQwen

    calls = []

    class Model:
        def generate(self, **kwargs):
            calls.append(kwargs)
            yield type("Result", (), {"audio": np.zeros(480, dtype=np.float32)})()

    engine = MlxQwen(MODEL, tmp_path)
    engine.model, engine.voices = Model(), {"asha": {"ref_audio": "a.wav", "ref_text": "नमस्ते"}}
    list(engine.generate("नमस्ते।", "asha", 0.25))
    assert calls[0]["temperature"] == 0.0 and calls[0]["top_k"] == 0
    assert calls[0]["repetition_penalty"] == 1.1 and calls[0]["ref_text"] == "नमस्ते"
