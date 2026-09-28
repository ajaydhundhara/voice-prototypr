# Voice Prototypr

A browser voice harness for a Hinglish real-estate voice agent. It proves the speech path (remote browser microphone, turn detection, recognition, short spoken replies, and interruption) before the property conversation and policy runtime are built.

- Harness design, decisions, and known limits: [docs/specs/browser-voice-plane.md](docs/specs/browser-voice-plane.md)
- Target product architecture and later milestones: [docs/specs/README.md](docs/specs/README.md)

**Status:** fake mode and the local model servers (Gemma recognition, Qwen synthesis) are verified on this machine. The full live path through LiveKit Cloud and a hosted LLM has not been run yet; those commands are marked as unverified.

## Layout

```text
src/voice_plane/   Python API, LiveKit worker, conversation engine, provider adapters
  api.py           Session API and static client (FastAPI): access, sessions, health
  worker.py        LiveKit Agents worker: audio capture, VAD, playback
  engine.py        Turn engine: recognition → reply → validated speech, interruption
  adapters.py      Gemma ASR, hosted LLM, Qwen TTS, and deterministic fakes
  endpoint.py      Turn boundaries from Silero speech probabilities
  inputs.py        Microphone subscription across disconnects and reconnects
  speech.py        Sentence splitting and the speech-segment gate
  tts_server.py    Local streaming Qwen3-TTS server (runs in .venv-models)
src/browser/       TypeScript client (Vite)
scripts/           run-asr and run-tts: start the local model servers
voices/            Reference recordings for the TTS voice (git-ignored)
tests/             pytest suite (no credentials or network needed)
docs/specs/        Specifications
```

## Requirements

- Python 3.11–3.13 (verified with 3.11.9)
- Node.js and npm (verified with Node 25.6.1)
- Live mode only: an Apple Silicon Mac for the local models (MLX), a LiveKit Cloud project, and an OpenAI-compatible streaming chat-completions endpoint

## Setup

```bash
python3.11 -m venv .venv
```

```bash
.venv/bin/pip install -r requirements.lock
```

```bash
.venv/bin/pip install -e . --no-deps
```

```bash
npm ci
```

`requirements.lock` pins runtime and development dependencies resolved from `requirements-dev.in` (which includes `requirements.in`) using pip-tools.

### Local model servers (live mode, verified)

The models run in a separate environment so the app stays light:

```bash
python3.11 -m venv .venv-models
```

```bash
.venv-models/bin/pip install -r requirements-models.lock
```

`requirements-models.lock` is resolved from `requirements-models.in`. The model weights (`mlx-community/gemma-4-e4b-it-4bit` and `mlx-community/Qwen3-TTS-12Hz-0.6B-Base-8bit`) are fetched from Hugging Face on first start if they are not already in `~/.cache/huggingface`.

The TTS voice comes from your own reference recording: add `voices/<name>.wav` and `voices/<name>.txt` as described in [voices/README.md](voices/README.md), and set `QWEN_VOICE=<name>`. The Qwen3-TTS Base model has no preset voices, and it does not officially support Hindi, so a Hindi reference recording is what gives it Hinglish pronunciation.

## Configuration

Copy `.env.example` to `.env` and fill it in. Settings are read from `.env` in the working directory or from environment variables. Never commit `.env`.

| Variable | Purpose |
|---|---|
| `VOICE_MODE` | `fake` (text turns, no credentials) or `live` (browser WebRTC) |
| `PUBLIC_ORIGIN` | Exact origin the browser uses, e.g. `http://localhost:8000` or the tunnel's `https://…` URL; state-changing requests from other origins are rejected |
| `DEMO_ACCESS_CODE` | Operator-issued code, at least 16 characters |
| `INTERNAL_SECRET` | Shared API/worker secret, at least 32 characters; identical in both processes |
| `INTERNAL_API_URL` | Where the worker reaches the API (default `http://127.0.0.1:8000`) |
| `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | LiveKit Cloud project (live) |
| `GEMMA_URL`, `GEMMA_HEALTH_URL`, `GEMMA_MODEL` | Local Gemma recognition server from `scripts/run-asr` (live) |
| `LLM_URL`, `LLM_HEALTH_URL`, `LLM_API_KEY`, `LLM_MODEL` | Hosted LLM (live) |
| `QWEN_URL`, `QWEN_HEALTH_URL`, `QWEN_MODEL`, `QWEN_VOICE` | Local TTS server from `scripts/run-tts`, and a voice name from `voices/` (live) |
| `VAD_*` | Turn-boundary timings; see `.env.example` for defaults |

`GET /health` reports `missing_configuration` with the missing keys, or each component as `ready`, `unavailable`, `model_not_loaded`, or `model_not_found`. It never returns secrets.

## Run in fake mode (verified)

Fake mode uses deterministic adapters: text turns in the browser, no microphone, no credentials.

```bash
npm run build
```

```bash
.venv/bin/uvicorn voice_plane.api:app --host 127.0.0.1 --port 8000
```

Open `http://localhost:8000`, enter the access code, press Unlock, then Start conversation, and type a turn. The API serves the built client from `dist/`.

## Run in live mode

Each command runs in its own terminal from the repository root.

1. Speech recognition on port 8081 (verified). The first transcription after start is slower (about 4 s versus about 1 s warm), so discard the first turn when benchmarking.

```bash
scripts/run-asr
```

2. Speech synthesis on port 8881 (verified). It loads and warms every voice before `/health` reports `"ok": true`.

```bash
scripts/run-tts
```

3. The API with `VOICE_MODE=live` in `.env`, as in fake mode (build the client first). `/health` should then show every component `ready` except `worker`.

4. The LiveKit worker (not yet verified):

```bash
.venv/bin/python -m voice_plane.worker start
```

The worker refuses to start without valid live configuration. For a remote browser, expose the API over HTTPS with a Cloudflare Quick Tunnel (`cloudflared` is not bundled), then set `PUBLIC_ORIGIN` to the tunnel URL and restart the API:

```bash
cloudflared tunnel --url http://127.0.0.1:8000
```

Only one session can be active; a second Start returns "busy". Use a headset for acceptance runs; speaker playback relies on browser echo cancellation.

## Checks (verified)

```bash
.venv/bin/python -m pytest
```

```bash
.venv/bin/ruff check .
```

```bash
.venv/bin/ruff format --check .
```

```bash
npm run check
```

`npm run check` runs the TypeScript compiler and Prettier. The tests use fakes and mocked HTTP only; real audio, LiveKit, and provider behavior must be exercised manually.

## Measuring latency

Open Diagnostics in the browser and use Export timing data to save `voice-timings.json`. Metrics per turn:

| Metric | Measured | Meaning |
|---|---|---|
| `endpointing_ms` | Worker | Trailing silence that closed the utterance |
| `asr_ms` | Worker | Gemma transcription time |
| `first_segment_ms` | Worker | LLM request to first complete sentence |
| `first_tts_chunk_ms` | Worker | Sentence to first Qwen audio chunk |
| `speech_end_to_first_audio_ms` | Worker | Caller stopped speaking → first frame handed to LiveKit |
| `audible_response_ms` | Browser | Caller stopped speaking → assistant audible in the browser |
| `audible_stop_after_interrupt_ms` | Browser | Barge-in detected → assistant audio stops in the browser (target p95 ≤ 300 ms) |

Browser metrics convert worker timestamps with a clock offset estimated from heartbeat round trips; each carries `clock_uncertainty_ms`. Speech end is estimated from audio duration and excludes VAD inference lag, so latencies read slightly low. Measurements pause while the tab is in the background. The audibility threshold (RMS 0.01) and 300 ms silence hangover in `src/browser/main.ts` should be checked against real Qwen audio. Interruption events carry `prior_state`; only `speaking` is a real barge-in.

## Demo and benchmark procedure

Acceptance for the harness is at least 50 conversational turns and 20 deliberate interruptions over two remote networks, with a headset (speaker results reported separately). Cover:

- Hindi, English, Hinglish, names, and lakh/crore phrases
- Pauses mid-sentence, corrections, silence, utterances over 30 seconds, speaker echo
- Interruption during recognition, reply generation, synthesis, and playback
- Microphone denial, network loss and reconnect within 15 seconds, worker shutdown
- A second simultaneous session and an invalid access code
- After End: no active microphone and no open provider request

Record p50/p95 for every metric above, and the results, in a benchmark report under `docs/`. No benchmark has been recorded yet.

## Troubleshooting

| Symptom | Check |
|---|---|
| "Setup required" on load | `/health` lists missing keys or unavailable components |
| "A required provider or the worker is unavailable" | Worker running and registered; Gemma/Qwen health URLs reachable; model loaded |
| "The reply could not finish" or "Speech output is unavailable" | One failed request recovers on the next turn. If it persists, Qwen stalled or disconnected mid-stream; restart the worker so no synthesis overlaps |
| Audio blocked | Press "Enable sound"; Chrome requires a user gesture |
| Every state-changing request returns 403 | `PUBLIC_ORIGIN` must exactly match the browser's origin |
| "Another session is active" | End it, or wait for the 15-second liveness expiry |

## Privacy

Raw audio and transcripts are kept in memory only and are not written to routine logs. Audio passes through LiveKit Cloud and transcript text reaches the hosted LLM; use synthetic or consented speech only.
