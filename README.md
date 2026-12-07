# Voice Prototypr

A browser voice harness for a Hinglish real-estate voice agent. It proves the speech path (remote browser microphone, turn detection, recognition, short spoken replies, and interruption) before the property conversation and policy runtime are built.

- Harness design, decisions, and known limits: [docs/specs/browser-voice-plane.md](docs/specs/browser-voice-plane.md)
- Target product architecture and later milestones: [docs/specs/README.md](docs/specs/README.md)

**Status:** fake mode, the local model servers (Gemma recognition, Qwen synthesis), and a live browser call through LiveKit Cloud and Groq have been run on this machine. No latency benchmark has been recorded yet. The [policy plane](docs/specs/policy-plane.md) data model and checks exist, but are not yet connected to calls.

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
  observe.py       Opt-in per-call records: transcript, timings, tokens, machine load
  calls.py         Call record review CLI (list, report, delete)
  tts_server.py    Local streaming Qwen3-TTS server (runs in .venv-models)
src/policy_plane/  Tenant policy and project facts: schema, checks, price freshness, call brief
src/crm/           CRM backend, being built (docs/specs/crm-build-plan.md): phase 1 foundation
src/browser/       TypeScript client (Vite)
projects/          Tenant policy, project facts, and source documents, per tenant and project
scripts/           voice: start/stop every voice service; call: ring a phone; run-asr, run-tts and run-llm: the
                   local model servers; crm-db, run-crm-api, run-crm-worker: the CRM
migrations/        CRM database migrations (Alembic, run as the owner role)
voices/            Reference recordings for the TTS voice (git-ignored)
tests/             pytest suite (no credentials or network needed); tests/crm/ needs the local CRM test database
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

Because the model has no Hindi training, spoken text is prepared for it:

- Replies and fixed lines are written in Devanagari; English words and brand names stay in Latin script, which the model reads well.
- Before synthesis only, `voice_plane.pronounce` rewrites digits, rupee amounts, and percentages as Hindi number words (`3.5` → `साढ़े तीन`, `1,634` → `एक हज़ार छह सौ चौंतीस`) and acronyms such as BHK and RERA in Devanagari; tenants add place names under `pronunciations` in `tenant.yaml`. Transcripts keep the original text.
- Fixed lines (the call opening for each greeting, clarifications) are rendered once and cached in `.cache/tts/` (git-ignored), so every call plays identical audio without synthesis delay. The worker pre-renders them at startup when the TTS server is running. The cache key includes the model, voice recording, and pronunciation, so a new recording re-renders automatically; delete `.cache/tts/` after changing TTS sampling flags.

## Configuration

Copy `.env.example` to `.env` and fill it in. Settings are read from `.env` in the working directory or from environment variables. Never commit `.env`.

| Variable | Purpose |
|---|---|
| `VOICE_MODE` | `fake` (text turns, no credentials) or `live` (browser WebRTC) |
| `PUBLIC_ORIGIN` | Exact origin the browser uses, e.g. `http://localhost:8000` or the tunnel's `https://…` URL; state-changing requests from other origins are rejected |
| `DEMO_ACCESS_CODE` | Optional operator-issued code, at least 6 characters (guesses are limited to 100 a minute). Empty means open access: the page unlocks itself and anyone who can reach it may start a session |
| `INTERNAL_SECRET` | Shared API/worker secret, at least 32 characters; identical in both processes |
| `INTERNAL_API_URL` | Where the worker reaches the API (default `http://127.0.0.1:8000`) |
| `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | LiveKit Cloud project (live) |
| `GEMMA_URL`, `GEMMA_HEALTH_URL`, `GEMMA_MODEL` | Local Gemma recognition server from `scripts/run-asr` (live) |
| `LLM_URL`, `LLM_HEALTH_URL`, `LLM_API_KEY`, `LLM_MODEL` | Chat LLM: local `scripts/run-llm` (default) or any OpenAI-compatible endpoint (live) |
| `QWEN_URL`, `QWEN_HEALTH_URL`, `QWEN_MODEL`, `QWEN_VOICE` | Local TTS server from `scripts/run-tts`, and a voice name from `voices/` (live) |
| `SIP_TRUNK_ID` | Optional LiveKit outbound SIP trunk (`ST_…`) for phone calls; empty disables them (see [Call a phone](#call-a-phone)) |
| `VOBIZ_SIP_DOMAIN`, `VOBIZ_USERNAME`, `VOBIZ_PASSWORD`, `VOBIZ_NUMBER` | Only for `scripts/test-vobiz-call`: the Vobiz outbound trunk's own SIP domain, its credential, and a number on the account |
| `PROJECT_DIR` | Optional project the agent answers about, such as `projects/ats-homekraft/grandstand` (live). Empty keeps the generic demo prompt |
| `VAD_*` | Turn-boundary timings; see `.env.example` for defaults |
| `TTS_PREBUFFER_MS` | Audio gathered before a reply sentence plays while the reply model is still writing (default 500, 0 disables). The LLM and TTS share the GPU; without it synthesis fell behind real time and words broke mid-way |
| `SILENCE_NUDGE_MS` | How long the caller may stay quiet after the agent speaks before it checks they can hear (default 5000, 0 disables). A second silence ends the call as `NO_RESPONSE`; see [call-script.md](docs/specs/call-script.md#caller-silence) |
| `CALL_RECORDS_DIR`, `CALL_RECORDS_DAYS` | Optional local call records for review, such as `.calls`, kept 7 days by default; empty disables them (see [Call records](#call-records)) |

`GET /health` reports `missing_configuration` with the missing keys, or each component as `ready`, `unavailable`, `model_not_loaded`, or `model_not_found`. It never returns secrets.

## Run in fake mode (verified)

Fake mode uses deterministic adapters: text turns in the browser, no microphone, no credentials.

```bash
npm run build
```

```bash
.venv/bin/uvicorn voice_plane.api:app --host 127.0.0.1 --port 8000
```

Open `http://localhost:8000`, enter the access code if one is configured and press Unlock, then Start conversation, and type a turn. The API serves the built client from `dist/`.

## Run the CRM backend (verified)

The CRM backend is being built task by task (`docs/specs/crm-build-plan.md`); phase 1, the foundation, is in place: workspaces isolated by row-level security, sign-in and roles, audit, background jobs, files and the live stream. It needs PostgreSQL 17 or newer.

Create the roles (`crm_owner`, `crm_app`, `crm_definer`) and the `crm` and `crm_test` databases, as a PostgreSQL superuser (by default the current user over the local socket):

```bash
scripts/crm-db create
```

Bring the development database to the latest migration, then seed it with the pilot workspace and a second one for trying isolation (set the `CRM_SEED_*` values in `.env` first):

```bash
scripts/crm-db migrate
```

```bash
.venv/bin/python -m crm.seed
```

Start the API on 127.0.0.1:8100 and the background worker:

```bash
scripts/run-crm-api
```

```bash
scripts/run-crm-worker
```

| Variable | Purpose |
|---|---|
| `CRM_DATABASE_URL` | PostgreSQL as `crm_app`, which owns nothing and cannot bypass row security |
| `CRM_MIGRATION_DATABASE_URL` | The same database as `crm_owner`; only migrations use it |
| `CRM_SIGNING_KEY` | At least 32 characters; signs short-lived file links |
| `CRM_WEB_ORIGIN` | Exact origin of the CRM web app; writes from any other origin are refused |
| `CRM_PORT` | Port on 127.0.0.1 (default 8100; the voice API keeps 8000) |
| `CRM_FILES_DIR` | Private folder for uploads (default `.crm-files`, git-ignored) |

`GET http://127.0.0.1:8100/health` answers `{"ok": true, "database": "reachable"}`, or 503. The CRM tests in `tests/crm/` run against `crm_test`, migrated once per run and emptied before each test; emptying refuses any database whose name does not end in `_test`. Without `scripts/crm-db create` they skip, and the first-journey tests fail.

## Run in live mode

To run each service by hand instead, run each command in its own terminal from the repository root.

1. Speech recognition on port 8081 (verified). The first transcription after start is slower (about 4 s versus about 1 s warm), so discard the first turn when benchmarking.

```bash
scripts/run-asr
```

2. Speech synthesis on port 8881 (verified). It loads and warms every voice before `/health` reports `"ok": true`. Synthesis is deterministic by default (`--temperature 0 --top-k 0 --repetition-penalty 1.1`): with the library's random sampling, the same Hinglish sentence was misread differently per request.

```bash
scripts/run-tts
```

3. Chat LLM on port 8082 (streaming verified with a Hindi prompt and the full Grandstand brief: about 3.6 s to first token on the first turn, 0.35 s afterwards, about 30 chunks/s; the worker prefills the prompt at call start). Defaults to `mlx-community/gemma-4-e4b-it-4bit` with thinking disabled, which Gemma 4 needs for latency; the 12B Gemma 3 was about 17 s cold and 12 chunks/s on an M4 Air. Set `LLM_LOCAL_MODEL` to change it and keep `LLM_MODEL` in `.env` identical.

```bash
scripts/run-llm
```

4. The API with `VOICE_MODE=live` in `.env`, as in fake mode (build the client first). `/health` should then show every component `ready` except `worker`.

5. The LiveKit worker (not yet verified):

```bash
.venv/bin/python -m voice_plane.worker start
```

The worker refuses to start without valid live configuration, or when `PROJECT_DIR` is set and the project fails its checks. Each call reloads the project, so edits apply to the next call; a call whose project fails its checks is refused with an on-screen error. For a remote browser, expose the API over HTTPS with a Cloudflare Quick Tunnel (`cloudflared` is not bundled), then set `PUBLIC_ORIGIN` to the tunnel URL and restart the API:

```bash
cloudflared tunnel --url http://127.0.0.1:8000
```

With `PROJECT_DIR` set, the page shows one button per call type the project defines
(`call_script.calls` in `tenant.yaml`): pick one before pressing Start, and the worker runs
that call. The scripts and how to add a call type are in
[docs/specs/call-script.md](docs/specs/call-script.md).

Only one session can be active; a second Start returns "busy". Use a headset for acceptance runs; speaker playback relies on browser echo cancellation.

## Call a phone

For testing, the agent can ring a phone number through a SIP trunk instead of waiting for a browser. LiveKit dials the number and the answered phone joins the room as the caller. One call at a time, same as the browser.

1. Create an outbound SIP trunk with a provider and put its details in `.env` (`VOBIZ_*` for [Vobiz](https://vobiz.ai/docs/integrations/livekit)).
2. Prove the phone path without the agent (verified with a Vobiz trial number): the phone rings, and answering gives ten seconds of silence. It creates the LiveKit trunk on first run and prints its ID.

   ```bash
   .venv/bin/python scripts/test-vobiz-call +91XXXXXXXXXX
   ```

3. Set `SIP_TRUNK_ID` in `.env` to the printed ID and restart the services (`scripts/voice down`, then `scripts/voice up`).
4. Have the agent place the call (not yet verified on a real call). An optional second argument is a call type from `GET /voice/calls`.

   ```bash
   .venv/bin/python scripts/call +91XXXXXXXXXX
   ```

The page offers the same thing: when `SIP_TRUNK_ID` is set, a "Call phone" form appears under the call type selector. Enter a 10-digit Indian number, pick the call type, and press Call phone; the page shows "Ringing", then "On the phone call", and End hangs up. The conversation happens on the phone, so the page shows no transcript; review it afterwards with the [call records](#call-records). The form only dials `+91` numbers. With no `DEMO_ACCESS_CODE`, it works only when the page is opened on this machine, never through a tunnel such as ngrok or cloudflared, so a stranger with the link cannot make it dial.

The script calls `POST /internal/calls`, which is loopback-only and needs `INTERNAL_SECRET`. The agent starts speaking once the phone is answered, and the call ends when either side hangs up. An unanswered, busy or rejected call returns `call_not_answered` with the SIP status.

Known limits: phone audio is 8 kHz, and the recognition and turn timings were tuned on browser audio; there is no answering-machine detection; only call numbers that have agreed to be called.

## Project facts (verified)

Each project lives in `projects/<tenant>/<project>/`: `project.yaml` holds the facts, and `sources/` holds the documents they cite. Tenant policy is `projects/<tenant>/tenant.yaml`. The format and rules are in [docs/specs/policy-plane.md](docs/specs/policy-plane.md). To check a project and print the brief a call would use:

```bash
.venv/bin/python -m policy_plane projects/ats-homekraft/grandstand
```

Pass `--today YYYY-MM-DD` to see how prices behave on another date; prices and offers stop being quoted 30 days after their effective date or last reconfirmation. Checks fail on price arithmetic, payment plans that do not sum to 100 %, carpet area larger than total area, citations of unknown or excluded sources, source files that do not match their checksums, and published versions without project manager approval.

## Checks (verified)

```bash
.venv/bin/python -m pytest
```

The CRM's first journey (`tests/crm/test_first_journey.py`) is marked to fail until the backend is built. After each run, a summary section lists where every unfinished step stops.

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
| `first_tts_chunk_ms` | Worker | Sentence to its first audio handed to playback (after the prebuffer, while the reply model is still writing) |
| `playback_stall_ms` | Worker | Audio gaps inside a sentence: synthesis fell behind playback (with `count`) |
| `speech_end_to_first_audio_ms` | Worker | Caller stopped speaking → first frame handed to LiveKit |
| `audible_response_ms` | Browser | Caller stopped speaking → assistant audible in the browser |
| `audible_stop_after_interrupt_ms` | Browser | Barge-in detected → assistant audio stops in the browser (target p95 ≤ 300 ms) |

Browser metrics convert worker timestamps with a clock offset estimated from heartbeat round trips; each carries `clock_uncertainty_ms`. Speech end is estimated from audio duration and excludes VAD inference lag, so latencies read slightly low. Measurements pause while the tab is in the background. The audibility threshold (RMS 0.01) and 300 ms silence hangover in `src/browser/main.ts` should be checked against real Qwen audio. Interruption events carry `prior_state`; only `speaking` is a real barge-in.

## Call records

With `CALL_RECORDS_DIR` set (for example `.calls`), the worker writes one JSON-lines file per call, named `<date>-<time>-<session prefix>.jsonl`:

- Every engine event sent to the browser: transcripts, sentences spoken, stage timings, interruptions, errors
- Token use per LLM reply and transcription: prompt, cached, and reply tokens, prefill time, generation speed, and context used (local mlx servers also report the context limit and prompt-cache hits)
- Machine load every 2 s: CPU, available memory, swap used and swapped in, and macOS memory pressure; per process (model servers found by port, and the worker) CPU, memory footprint, and page-ins. Footprint, not resident size, shows an MLX model's memory; page-ins during a call mean weights were read back from disk or swap
- How the call ended (`script_complete`, `room_disconnected`, `browser_absent`, `api_heartbeat_failed`, `microphone_stream_failed`, `worker_exit`)

Review them with:

```bash
.venv/bin/python -m voice_plane.calls
```

```bash
.venv/bin/python -m voice_plane.calls report
```

`report` takes a record name or any unique part of it and defaults to the latest call; `delete NAME` or `delete --all` removes records. Records contain caller speech as text: the files are readable only by their owner, are never written to logs, and are deleted after `CALL_RECORDS_DAYS`. Browser-measured metrics (`audible_*`) are not in the record; export them from Diagnostics.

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

Raw audio and transcripts are kept in memory only and are not written to routine logs. Opt-in call records (`CALL_RECORDS_DIR`) store transcripts locally for review, owner-only, and delete them after `CALL_RECORDS_DAYS`. Audio passes through LiveKit Cloud and transcript text reaches the hosted LLM; use synthetic or consented speech only.
