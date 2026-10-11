"""Local streaming Qwen3-TTS server for the voice harness (run in .venv-models).

Protocol (what `adapters.Qwen` consumes):
  POST /v1/audio/speech/stream  {"model", "voice", "input", "streaming_interval"}
    -> NDJSON lines: {"event": "audio", "audio": <base64 s16le mono>, "sample_rate_hz",
       "audio_encoding": "linear16"} ... then {"event": "done"} or {"event": "error", "code"}.
  GET /health -> {"ok", "loaded_models": [model], "voices": [...]}

Unlike the reference runner, synthesis stops as soon as the client disconnects, so a barge-in
releases the model within one streaming interval.

Base models clone a voice from a reference recording: each voice is `<voices>/<name>.wav`
plus `<name>.txt` holding its exact transcript. CustomVoice models take a preset speaker name.
"""

import argparse
import asyncio
import base64
import json
import logging
from collections.abc import AsyncIterator, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

log = logging.getLogger("voice_plane.tts_server")


class SpeechRequest(BaseModel):
    model: str
    voice: str
    input: str = Field(min_length=1, max_length=1000)
    streaming_interval: float = Field(default=0.25, ge=0.1, le=2.0)


def pcm16(audio) -> bytes:
    samples = np.clip(np.asarray(audio, dtype=np.float32).reshape(-1), -1.0, 1.0)
    return (samples * 32767).astype("<i2").tobytes()


# Deterministic decoding: without Hindi training, sampling at the library default (0.9) made the
# same Hinglish sentence come out differently per request, sometimes spelled or misread.
SAMPLING = {"temperature": 0.0, "top_k": 0, "repetition_penalty": 1.1}


class MlxQwen:
    """Owns the model on a single thread; MLX calls are never made concurrently."""

    def __init__(self, model_name: str, voices: Path, sampling: dict | None = None):
        self.model_name, self.voices_dir = model_name, voices
        self.sampling = SAMPLING if sampling is None else sampling
        self.thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="qwen-tts")
        self.model = None
        self.sample_rate = 24000
        self.voices: dict[str, dict] = {}
        self.ready = False

    def load(self):
        from mlx_audio.tts.utils import load_model

        self.model = load_model(self.model_name)
        self.sample_rate = self.model.sample_rate
        kind = getattr(self.model.config, "tts_model_type", "base")
        if kind == "custom_voice":
            self.voices = {name: {"voice": name} for name in self.model.supported_speakers}
        else:
            for wav in sorted(self.voices_dir.glob("*.wav")):
                text = wav.with_suffix(".txt")
                if text.exists() and text.read_text().strip():
                    self.voices[wav.stem] = {
                        "ref_audio": str(wav),
                        "ref_text": text.read_text().strip(),
                    }
        if not self.voices:
            raise SystemExit(
                f"No voices for {kind} model: add <name>.wav and <name>.txt to {self.voices_dir}"
            )
        for voice in self.voices:
            for _ in self.generate("नमस्ते।", voice, 0.5):
                pass
        self.ready = True

    def generate(self, text: str, voice: str, interval: float) -> Iterator[bytes]:
        for result in self.model.generate(
            text=text,
            lang_code="auto",
            stream=True,
            streaming_interval=interval,
            split_pattern="",
            **self.sampling,
            **self.voices[voice],
        ):
            yield pcm16(result.audio)


def create_app(engine, startup_load: bool = True) -> FastAPI:
    lock = asyncio.Lock()
    loop_thread = getattr(engine, "thread", None) or ThreadPoolExecutor(max_workers=1)

    async def on_thread(fn, *args):
        return await asyncio.get_running_loop().run_in_executor(loop_thread, fn, *args)

    @asynccontextmanager
    async def lifespan(app):
        if startup_load:
            await on_thread(engine.load)
        yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    async def health():
        return {
            "ok": engine.ready,
            "loaded_models": [engine.model_name] if engine.ready else [],
            "voices": sorted(engine.voices),
        }

    @app.post("/v1/audio/speech/stream")
    async def speech(body: SpeechRequest, request: Request):
        if not engine.ready:
            return JSONResponse({"error": "not_ready"}, status_code=503)
        if body.model != engine.model_name:
            return JSONResponse({"error": "model_not_loaded"}, status_code=404)
        if body.voice not in engine.voices:
            return JSONResponse({"error": "unknown_voice"}, status_code=404)

        async def events() -> AsyncIterator[bytes]:
            async with lock:
                chunks = await on_thread(
                    engine.generate, body.input, body.voice, body.streaming_interval
                )
                sentinel = object()
                try:
                    while True:
                        if await request.is_disconnected():
                            return  # barge-in: stop synthesis and release the model
                        chunk = await on_thread(next, chunks, sentinel)
                        if chunk is sentinel:
                            break
                        if chunk:
                            event = {
                                "event": "audio",
                                "audio": base64.b64encode(chunk).decode(),
                                "sample_rate_hz": engine.sample_rate,
                                "audio_encoding": "linear16",
                            }
                            yield (json.dumps(event) + "\n").encode()
                    yield b'{"event":"done"}\n'
                except Exception:
                    # Never log request text or audio.
                    log.error("synthesis_failed")
                    yield b'{"event":"error","code":"synthesis_failed"}\n'
                finally:
                    await on_thread(chunks.close)

        return StreamingResponse(events(), media_type="application/x-ndjson")

    return app


def main():
    parser = argparse.ArgumentParser(description="Local streaming Qwen3-TTS server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8881)
    parser.add_argument("--model", default="mlx-community/Qwen3-TTS-12Hz-0.6B-Base-8bit")
    parser.add_argument("--voices", type=Path, default=Path("voices"))
    parser.add_argument("--temperature", type=float, default=SAMPLING["temperature"])
    parser.add_argument("--top-k", type=int, default=SAMPLING["top_k"])
    parser.add_argument("--repetition-penalty", type=float, default=SAMPLING["repetition_penalty"])
    args = parser.parse_args()
    sampling = {
        "temperature": args.temperature,
        "top_k": args.top_k,
        "repetition_penalty": args.repetition_penalty,
    }
    import uvicorn

    logging.basicConfig(level=logging.INFO)
    uvicorn.run(
        create_app(MlxQwen(args.model, args.voices, sampling)), host=args.host, port=args.port
    )


if __name__ == "__main__":
    main()
