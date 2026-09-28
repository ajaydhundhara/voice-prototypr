# Real-Estate Hinglish Voice Agent — Reuse Audit of `sales-agent`

Audit date: 2026-09-26. Read-only audit. No code was modified, no calls were run, and no secret values were printed.
Scope: `sw-agent/` (Python voice agent and policy runtime), `whatsapp-bot/` (Node backend, WhatsApp, and the de-facto CRM), and `swchat/` (Vue supervisor UI). The virtualenv (`p3venv312/`), `node_modules`, `tmp/`, and the recording and corpus contents were excluded.
Paths are relative to the repo root. `WB` = `whatsapp-bot/backend`. `SA` = `sw-agent`.

---

## 1. Project snapshot

- **What it does:** a SaralWeb/"PDN27" B2B lead qualifier for Indian manufacturers (IKIGROW fresheners, Weldrite, Pyoura, APCA solar). Click-to-WhatsApp ad leads are called in Hindi. The agent qualifies retailer vs personal use, gets consent to send a WhatsApp catalog, and nudges the lead toward a paid sample order. There is a real-estate demo (Spaze Kalistaa, Gurgaon), but it is local-browser only.
- **Three services:**
  - `sw-agent`: a custom asyncio voice server (`server.py` + `agent.py`, about 5.2k LOC) plus a long-horizon planning runtime (`long_horizon_runtime/`, `agent_policy/`).
  - `whatsapp-bot`: Express, WebSocket, and Postgres 17 with plv8. It is the system of record, the supervision API, and the Meta WhatsApp Cloud API integration.
  - `swchat`: Vue 3/Pinia. It is the supervisor UI for approvals, live-call monitoring, and takeover.
- **Voice stack:** everything is local on Apple Silicon (MLX).
  - STT: Gemma-4-E4B audio ASR in production. Whisper-vaani-hindi and Google STT v2 are switchable alternatives.
  - LLM: Gemma-4-E4B text via an OpenAI-compatible local server.
  - TTS: Qwen3-TTS 1.7B 8-bit with streaming and voice cloning. Google Chirp3 is the alternative.
  - VAD: TEN VAD.
  - Echo cancellation: WebRTC AEC.
  - No LiveKit or Pipecat.
- **Telephony:** Tata Smartflo click-to-call. Tata opens a Twilio-style μ-law 8 kHz WebSocket media stream back to the server. **It is currently hard-disabled in code in both repos** (`SA/config.py:368`, `WB/helpers/integrations.js:6`).
- **Key decisions:**
  - Deterministic-first state machine: fixed policy decides *what* may happen; the LLM only phrases it (`SA/policy_v1.md`).
  - Supervised execution: actions become policy snapshots that humans approve in strict mode.
  - The agent runtime is stateless; `whatsapp-bot` holds the canonical state.
  - A ProbLog-style utility evaluator picks lead-level next actions.
  - Replay/eval corpora gate policy changes.
- **Deployment:** a single Mac (`m5agent1`) runs the DB, all three apps, and three MLX model servers under launchd. There is no Docker and no CI. Off-box backups are disabled. Concurrency is 1 call.

---

## 2. Checklist

Status: Present / Partial / Missing / Unknown / N/A.

| ID | Check | Status | Evidence | Note |
|---|---|---|---|---|
| A1 | Components & languages | Present | `SA/server.py:1010-1221`, `SA/long_horizon_runtime/`, `WB/server.js`, `swchat/src` | Python 3.12 asyncio + aiohttp + websockets; Node 20 Express; Vue 3; Postgres 17/plv8 |
| A2 | Voice framework | Present (custom) | `SA/requirements.txt`, `SA/agent.py` | Hand-rolled pipeline; no LiveKit/Pipecat |
| A3 | Inter-service comms | Present | `WB/helpers/agent-control.js:31-39`, `WB/helpers/agent-wss.js`, `WB/routes/voice-supervision/index.js:1750`, `WB/helpers/voice-monitor-wss.js:112-170` | Agent opens an outbound WS `/agent-control`; HTTP both ways (`/schedule-call`, `/agent1/internal/call-outcome`); no message bus |
| A4 | Deployment | Partial | `SA/launchd/*.plist`, `SA/launchd/README.md:57-117`, `SA/tools/pdn27-deploy`, `WB/services/*.service` | launchd on one Mac with rsync deploys; no containers, IaC, or CI |
| A5 | Hosting region | Unknown | `WB/backend/specs/agent1/deployment_topology_v1.md:13-31` (AWS target, no region); `SA/launchd/hosts/m5agent1.env` | On-prem Mac in practice; no `ap-south-1` anywhere |
| B1 | Telephony provider | Partial | `SA/call_scheduler.py:474-538`, `WB/routes/transports/voice-tata-smartflo/smartflo-api.js:84-170` | Tata Smartflo C2C built, but `TELEPHONY_ENABLED=False` (`SA/config.py:368`, `WB/helpers/integrations.js:6`) |
| B2 | Indian numbers | Partial | `SA/http_server.py:294-305`, `WB/helpers/common.js` convertToE164 | 10-digit/+91 normalisation ("simple hack"); caller ID comes from DB/env |
| B3 | SIP vs WebRTC | Partial | `SA/server.py:299-318`; `SA/browser_call/app.js` | WebSocket media stream only; no SIP; browser path is getUserMedia→μ-law over WS |
| B4 | Codec/resampling | Present | `SA/config.py:222-224`, `SA/audio_utils.py:32-38`, `SA/tts/src/telephony_stream.py:142-156`, `SA/vad.py:83-104` | μ-law 8 kHz 20 ms frames; 24k→8k (`audioop.ratecv`), 8k→16k for VAD |
| B5 | Call recording | Partial | `SA/call_recorder.py:129-203,334-381` | Stereo WAV + JSON (full transcript and raw LLM output) on local disk; S3 archive disabled |
| B6 | Warm transfer to human | Partial | `SA/agent.py:5058-5096`, `4709-4741`; `SA/http_server.py:114-126` | Supervisor barges into the same media stream from a browser; no PSTN transfer to a sales phone |
| B7 | Outbound dialer | Partial | `SA/call_scheduler.py`, `SA/postgres_call_queue.py:367-398` | Scheduler + priority queue exist; prod uses the JSON queue (`.env.production:8`); 1 concurrent call |
| B8 | Answering-machine detection | Partial | `SA/agent.py:694-709` | Keyword match on ASR text only ("message", "beep"…); no audio AMD |
| B9 | 140/160-series readiness | Missing | grep: no hits | No number-series config or validation for promotional vs service caller IDs |
| C1 | VAD | Present | `SA/vad.py:40-50,176-183`; `SA/config.py:213-215` | TEN VAD 16 kHz, thr 0.5; **module-level singleton state shared across calls** |
| C2 | Endpointing config | Present | `SA/config.py:151-194`; `.env.production:103` | End silence 450 ms (prod), fast-ack 300 ms for some states; no semantic turn detector |
| C3 | Barge-in | Partial | `SA/config.py:308` (`TTS_ACTIVE_BARGE_IN_ENABLED=False`); `SA/agent.py:3281-3286`, `1131-1251`, `1538-1571` | Off everywhere; caller audio dropped while bot speaks. If enabled: TTS stops per frame, but the LLM is not cancelled, there is no Tata `clear` event, and MLX synthesis continues |
| D1 | STT provider | Present | `SA/server.py:1030-1062`; `SA/asr.py:130-183,544-560,713-760`; `.env.production:54` | Gemma-4 audio (prod) / Whisper vaani-hindi / Google v2 `hi-IN` |
| D2 | Streaming STT | Missing | `SA/agent.py:899-915` | Batch per endpointed utterance; no partials |
| D3 | Hindi/Hinglish config | Partial | `SA/asr.py:317-343`; `SA/config.py:251-254` | `hi`/`hi-IN` + prompt "may be Hindi or Hinglish"; English terms often land in Devanagari |
| D4 | Script normalization | Missing | `SA/agent_policy/sales/execution/shared/input_parser.py:54-63,605-618` | Tiny correction table; regexes cover both scripts; no transliteration layer |
| D5 | Keyword boosting | Missing | `SA/asr.py` (no phrase sets / initial_prompt) | Project names, sectors, and builder names won't be boosted |
| D6 | Spoken-number (lakh/crore) | Missing | `input_parser.py:204-209`; `SA/agent_policy/sales/execution/voice/real_estate.py:28` | Digit regexes only; "dedh crore" / "pachaas lakh" unparsed |
| E1 | LLM model & fallback | Partial | `SA/agent_policy/sales/execution/shared/llm_client.py:53-99`; `SA/config.py:244-250`; `engine.py:753-770` | Local Gemma-4-E4B 4-bit; no second model; deterministic fallback line |
| E2 | Prompt location | Present | `shared/prompting.py:9-39,153-224`; `configs/execution/prompt_profiles/voice_sales_v1.json`; `configs/suppliers/*.json` | Code + versioned JSON; prompt forces Devanagari output |
| E3 | State machine | Present | `shared/policy.py:2046-2157` (`transition_call_state`, `deterministic_policy_response`); `shared/pipeline.py:127-329` | OPENING→…→GRACEFUL_EXIT; LLM only if deterministic returns None |
| E4 | Tool calling | Partial | `shared/validation.py:299`; `voice/engine.py:1110-1126` | Structured JSON actions validated in code; side effects post-call via webhook; no in-call tools |
| E5 | RAG / KB versioning | Partial | `configs/knowledge/spaze_kalistaa_v1.json` (page-cited facts, `source.version`) | Static JSON facts; no retrieval, embeddings, or price sheet |
| E6 | History / summarization | Partial | `voice/engine.py:997-1037` | Last turn + 120-char summary + upstream prior-call summary |
| E7 | Prompt caching | Missing | `shared/shortcut_cache.py`; `pipeline.py:177` | Response shortcut cache is effectively write-only in prod; no KV/prefix cache |
| E8 | Filler during slow tools | Missing | `SA/config.py:174-186` (fast-ack = endpointing only) | No "ek second" fillers |
| F1 | TTS provider/voice | Present | `.env.production:65-100`; `SA/tts/__init__.py:14-28`; `SA/voice_pipeline/local_mlx_tts_runner.py` | Qwen3-TTS 1.7B 8-bit MLX, cloned reference voice; Google Chirp3 alternative |
| F2 | TTS streaming | Partial | `SA/agent.py:1253-1323,2275-2824`; `SA/tts/src/local_http.py:177-256` | Per-sentence streaming; LLM text is not streamed into TTS |
| F3 | TTS text normalization | Missing | `local_mlx_tts_runner.py:790-813` | No ₹/lakh/crore/BHK/date/phone expansion |
| F4 | Instant stop on barge-in | Partial | see C3 | Frame-level stop exists but is unused; runner holds a global lock and does not abort |
| G1 | Per-stage timing | Present | `SA/agent.py:384,689,770-822,2844-2873`; `logs/qwen3-tts-runner-latency.jsonl` | `response_lag` (end of speech → first TTS byte) logged per turn |
| G2 | End-to-end streaming | Partial | `llm_client.py:72-99` | ASR batch → LLM non-streaming → TTS streaming |
| G3 | Measured numbers | Partial | `notes/milestone-1.2/tts/checkpoint-qwen3-pdn-suitability.md:25-37`; `…/checkpoint-qwen3-mlx-latency.md:489`; runner log | TTS first chunk ~160 ms warm; Gemma ASR ~1.5 s (1 sample); runner non-stream p50 3.9 s / p95 17.5 s; **phone-path E2E p50/p95 never measured** |
| H1 | Where rules live | Partial | `shared/policy.py` (2256 LOC), `configs/execution/policy_profiles/sales_default_v1.json`, `configs/planning/*.yaml` | Code + YAML/JSON; some rules prompt-only |
| H2 | Versioning & rollout | Partial | `agent_policy/sales/planning/policy.py:226-272` (`PolicyVersion` with config sha256 and git rev); `long_horizon_runtime/protocol.py` | Planning policy versioned and reported; no per-tenant or percentage rollout |
| H3 | Input guard | Partial | `shared/policy.py:127-136`; `validation.py:32-42,139-142` | Regex intent guards; ASR-confidence guard can never fire (`engine.py:452-458`); no injection/abuse filter |
| H4 | Output guard before TTS | Partial | `validation.py:299-428` | Schema, allowed actions per state, sentence cap, repeat guard; **no content/claims check** |
| H5 | Tool authz & limits | Present (planning) | `long_horizon_runtime/policy_projection.py:62-91,256-298`; `WB/helpers/supervised-execution.js:184-207,2203`; `WB/routes/txns/supervision/index.js:195-250` | Strict-mode review, cooldowns, repeat limits; voice calls exempt in prod YAML |
| H6 | Pre-call gate | Partial | `SA/call_scheduler.py:100-109,215-226,334-377`; `SA/holiday_calendar.py`; `WB/sql/migrations/20260729_voice_call_queue.sql` (`authorization_basis`) | Window, holidays, and daily cap exist, but window sources disagree (8–20 / 9–20 / 9:30–17:30); **no DND scrub**; attempt counters not enforced |
| H7 | Opt-out handling | Partial | `shared/policy.py:800-815`; `real_estate.py:18`; `WB/sql/fns/handle_opt_in.sql` | Voice "mat karo" ends the call → NEGATIVE_DNC; plain "no" is conflated with DNC; WhatsApp STOP is undone by any later message; AI WhatsApp send path ignores `opted_in` |
| H8 | AI + recording disclosure | Missing | `SA/call_script`; `configs/suppliers/ikigrow.json` (agent_name "Rahul") | Human persona; no AI disclosure; no recording notice |
| H9 | Escalation triggers | Partial | `SA/agent.py:5058-5110`; `planning/replay.py:2611-3098`; `WB/helpers/agent-automation.js:1885-1935` | In-call escalation is supervisor-initiated only; planning-level handoff reasons exist |
| H10 | Forbidden-claims checks | Partial | `voice/engine.py:366-382`; `prompting.py:70-71`; `real_estate.py:175-181` | Prompt-only (and truncated to 4 items); real-estate demo hard-routes price/RERA/possession to advisor |
| I1 | Lead qualification fields | Partial | `planning/models.py:151-195`; `real_estate.py` summary dict | B2B fields; real-estate captures only unit type, budget string, timeline text, and visit flag |
| I2 | Site-visit scheduling | Missing | README; `real_estate.py:195-200` | Visit preference is kept in in-memory session only; no slots or calendar |
| I3 | Price-sheet source of truth | Missing | `configs/knowledge/spaze_kalistaa_v1.json` (`advisor_confirmation_required`) | No price or inventory data model |
| I4 | Multi-project / multi-tenant | Partial | `configs/suppliers/*.json`; `voice/engine.py:169-187,1253-1261`; `specs/multiple-agents.md`; `WB/routes/txns/txns.js:57-66` (swhandle isolation) | Supplier profile per tenant; `swhandle` tenant isolation in DB |
| J1 | WhatsApp API | Present | `WB/routes/transports/whatsapp/whatsapp-api.js:373-487`; `meta-templates-api.js` | Official Meta Cloud API + Embedded Signup; tokens AES-encrypted |
| J2 | Templates & 24h window | Present | `WB/helpers/supervised-execution.js:41,1197-1231,1415-1446,1794-1811` | Window enforced for AI sends; 131047/131049 classified |
| J3 | Opt-in records | Partial | `WB/sql/fns/handle_opt_in.sql`; `WB/routes/txns/contacts/bulk-upload.js:125-127` | STOP/RESUME boolean only; bulk upload auto-sets opted_in; no purpose or source |
| J4 | Brochure / location send | Partial | `WB/helpers/supervised-execution.js:632-705,814,1355` | Document artifacts (catalog/pricelist PDFs) supported; outbound location message not found |
| J5 | Supervisor features | Partial | `swchat/src/components/AgentPanel.vue`; `WB/routes/voice-supervision/index.js:808-915,1966,2044-2120`; `useLiveCallMonitor.js` | Approvals, handoff, live listen/intervene, call outcome and transcript: yes. "Hot-lead" alerts: no. Supervisors use the web UI and FCM, not WhatsApp |
| J6 | Auth & RBAC | Partial | `WB/routes/txns/auth/index.js:7-80,131-198`; `WB/helpers/auth.js` | JWT + capability model; several endpoints skip capability checks; human and agent JWTs share one secret |
| K1 | CRM | Partial | `WB/sql/fns/*.sql`, schemas `saralweb_folders/fviews/masters` | Custom Postgres is the CRM; no external CRM connector |
| K2 | Field mapping / sync direction | N/A | — | No external CRM |
| K3 | Lead dedupe | Partial | `WB/sql/fns/handle_message.sql:44-45`; routing last-10-digit match | Phone-based, naive E.164 |
| K4 | Idempotency | Present | `handle_message.sql:92` (ON CONFLICT wamid); `supervised-execution.js:1668,2215`; `voice-supervision/index.js:1254-1260`; `SA/postgres_call_queue.py:288,600-640` | Execution markers, advisory locks, outbox with dead-letter |
| K5 | Retries / failure handling | Partial | `WB/helpers/broadcast-campaigns.js:10-18,241-256`; `WB/routes/transports/whatsapp/index.js:171-176`; replay scripts | Ack-then-process; failures are logged and replayed manually |
| K6 | Write-back (transcript/summary/outcome/consent) | Partial | `WB/routes/voice-supervision/index.js:1234-1260,1750`; `SA/voice/engine.py:1104-1161` | Outcome, followup action, and prospect tags written; transcript proxied from sw-agent disk; no consent/purpose fields |
| L1 | PII redaction in logs | Missing | `SA/call_queue.py:386`, `SA/call_scheduler.py:509`, `SA/agent.py:674-715`; `WB/routes/transports/whatsapp/index.js:155-156`; `WB/routes/txns/auth/index.js:145` | Phones and transcripts logged raw; **login payload incl. password logged under DEBUG** |
| L2 | Recording storage & retention | Missing | `SA/http_server.py:138-143` (`/recordings` static, `show_index=True`, CORS `*`, bind `0.0.0.0`); no deletion code | **Recordings are served unauthenticated with directory listing**; no retention policy |
| L3 | Encryption | Partial | `WB/helpers/encryption.js`; `SA/http_server.py:226-237`; `SA/server.py:1177-1192` | Tokens and passwords protected; recordings and DB plaintext; sw-agent TLS silently falls back to HTTP |
| L4 | Secrets management | Partial | `~/.env.*` via `WB/helpers/env.js`; `SA/launchd/env/*` (blank templates) | Home-dir dotenv; no vault; no committed secrets found |
| L5 | Access control | Partial | `WB/routes/txns/supervision/index.js:274-395`; `WB/routes/voice-supervision/index.js:344`; `WB/routes/transports/voice-tata-smartflo/smartflo-api.js:194-206` + `index.js:329-372` | Gaps: unauthenticated Smartflo recording routes with `swhandle` string-interpolated into SQL; unauthenticated sw-agent `/schedule-call`, `/live-call/*` |
| L6 | Consent / purpose records | Partial | `WB/sql/migrations/20260729_voice_call_queue.sql` (`authorization_basis`, source evidence); `SA/http_server.py:330` | Good call-authorization evidence design; no DPDP purpose/notice/withdrawal model |
| M1 | Tracing | Missing | grep: no OTel/Sentry/Prometheus | Plain logs + JSONL |
| M2 | Transcript storage | Partial | `SA/call_recorder.py:334-381`; `WB` supervision events | Disk JSON per call; not in DB |
| M3 | Call outcome tracking | Present | `SA/tools/agent-call-outcome-report`, `sales-*-report`, `lead-lifecycle-report`; `WB/routes/voice-supervision/index.js:808-915` | Daily emailed reports |
| M4 | Unit / integration tests | Present | `SA/tests/` (32 files, ~457 tests); `WB/backend/test` (32 files, ~274 `it`); `swchat/tools/*.mjs` | unittest / mocha; DB integration tests gated by DSN |
| M5 | Conversation evals | Present | `agent_policy/sales/planning/eval/` (assertions, metrics); `SA/call_evaluator.py`, `SA/tests/call_evaluate.py` (Gemini LLM judge); `tests/test_voice_first_milestone.py`; `tests/test_real_estate_browser_policy.py` | Replay corpora, a frozen baseline, and audio LLM-judge |
| M6 | Dashboards / alerting | Missing | `SA/email_notifier.py` (per-call email only) | No outage/crash/backup alerts; no CI |
| N1 | Concurrency limits | Partial | `SA/config.py:412` (`MAX_CONCURRENT_CALLS=1`); `local_mlx_tts_runner.py:193,285` (global lock) | Effectively 1 call; shared VAD/ASR state unsafe for >1 |
| N2 | Vendor outage fallback | Partial | `SA/agent.py:1384-1453` (TTS stream→non-stream→cache); env-switch ASR/TTS | No automatic cross-vendor failover |
| N3 | Fallback to human queue | Partial | `WB/helpers/agent-automation.js:1885-1935`; `SA/call_scheduler.py:334-377` | Handoff to supervisor thread; no live human call queue |
| N4 | Rate limiting | Partial | scheduler caps; `broadcast-campaigns.js` 429 backoff | No inbound HTTP rate limiting |
| N5 | Error handling / backups | Partial | `SA/server.py:1014-1020`; `SA/tools/pg_wal_daily_upload:5-6`, `pg_monthly_basebackup`, `take_backup`, `launchd/run-media-backup` (all `exit 0`) | Try/catch everywhere; **all backups disabled** on a single-box prod |
| O1 | Cost tracking | Missing | grep: none; `llm_client.py` ignores `usage` | No per-call/per-minute cost by component |

---

## 3. Architecture decisions

### Worth reusing
1. **Deterministic-first turn policy** (`shared/pipeline.py`, `shared/policy.py`). Code decides the allowed actions per state; the LLM only phrases the reply, and its JSON is validated (`validation.py`). This is the right skeleton for "rules in code, not prompts".
2. **Closed-world, page-cited knowledge file** (`spaze_kalistaa_v1.json` + `real_estate.py`). Facts carry brochure page numbers and a `source.version`, and price/RERA/possession questions are routed to an advisor. That is exactly the real-estate guardrail pattern; generalise it to a versioned project-doc store.
3. **Versioned policy identity** (`PolicyVersion`: name, config sha256, rule-set version, git revision, reported at runtime). Reuse it for the 4-checkpoint policy engine.
4. **Supervised execution and approval model** (`supervised-execution.js`, strict mode, `pending_override`, execution markers). This maps onto "escalate negotiation/discounts" and supervisor approvals.
5. **Call-queue compliance design** (`postgres_call_queue.py`, `20260729_voice_call_queue.sql`, `call-queue-schema.md`). It already has `authorization_basis` with source evidence, SKIP LOCKED leases, an outbox, a dead-letter queue, idempotency keys, and recording checksums. This is a good base for consent records and attempt limits.
6. **Agent stateless, backend owns canonical state** (`deployment_topology_v1.md`). The agent opens an outbound WS to the control plane, which lets voice workers scale horizontally.
7. **Live monitor / intervene / release** (`agent.py:4709-5096`, `useLiveCallMonitor.js`). Supervisor barge-in into the live media stream is a reusable warm-handoff primitive.
8. **Meta Cloud API integration** with the 24h-window logic, template selection, and error classification.
9. **Eval culture**: replay corpora with hard assertions, a frozen baseline, an LLM-judge over stereo recordings, and TTS→ASR round-trip regression.
10. **Per-turn timing diagnostics** (`response_lag`, TTS stream stats).

### Change for the new project
1. **Telephony.** Replace the disabled Tata Smartflo C2C WebSocket with a SIP trunk to an Indian DID/140-series provider through LiveKit SIP or Pipecat. That gives barge-in `clear`, transfer, and AMD out of the box.
2. **Streaming everywhere.** Batch ASR + non-streaming LLM + per-sentence TTS cannot reach p50 < 1.0 s. Move to streaming STT with partials, a streaming LLM with first-clause TTS, and a semantic turn detector.
3. **Barge-in.** Enable it, and on interrupt cancel the LLM, TTS synthesis, and the telephony buffer together. The current design drops caller audio while the bot is speaking.
4. **Hosting.** Replace the single Mac with MLX models by India-region cloud GPU or managed Indian-language vendors. This is needed for DPDP residency, concurrency, and uptime. Keep local MLX only for dev.
5. **Model choice.** Gemma-4-E4B 4-bit is too small for reliable Hinglish reasoning, tool use, and RAG. Use a stronger hosted model with a fallback chain and prompt caching.
6. **Policy engine.** Lift rules out of the 2.2k-LOC regex module into a declarative, versioned policy config evaluated at 4 checkpoints, and add a post-generation output guard for claims, prices, and discrimination.
7. **Persona and disclosure.** Drop the human persona ("Rahul"/"Seema"), and add AI and recording disclosure at call start.
8. **CRM.** Add a real-estate CRM adapter layer (LeadSquared/Sell.Do/Salesforce, etc.) with field mapping, instead of the bespoke plv8 CRM.
9. **Security baseline.** Authenticate all sw-agent HTTP endpoints, remove the public `/recordings` index, make TLS mandatory, and add PII redaction.

---

## 4. Top 10 gaps (ranked)

| # | Priority | Gap | Effort | Suggested fix |
|---|---|---|---|---|
| 1 | Critical | **Unauthenticated recordings and call-control endpoints.** `/recordings` is a static index bound to `0.0.0.0` with CORS `*` (`SA/http_server.py:138-193`). `/schedule-call` and `/live-call/*` have no auth. Smartflo recording routes have no auth and interpolate SQL (`smartflo-api.js:194-206`). | S | Put behind service auth (mTLS/JWT) and signed short-TTL URLs; parameterise SQL; bind to localhost/private net. Do not reuse as-is. |
| 2 | Critical | **No pre-call compliance gate.** No DND/NCPR scrub, no 140/160-series handling, no enforced attempt limits, and inconsistent calling windows (`call_scheduler.py:100-109`, `config.py:390`, planning YAML, `policy_v1.md`). | M | Build a `PreCallGate` service: consent record lookup (purpose + timestamp + source), DND API scrub with a cached result, a single 09:00–21:00 IST window config, per-lead attempt caps, and caller-ID series validation. Every block is logged with the policy version. |
| 3 | Critical | **No AI or recording disclosure; human persona.** (`call_script`, `ikigrow.json`) | S | Make a mandatory scripted opening (not LLM-generated) a call-start checkpoint, and record that it was played. |
| 4 | Critical | **Privacy/DPDP.** Raw phones, transcripts, and a login password are logged (`WB/.../auth/index.js:145`). There is no retention/deletion, no purpose records, cross-border Gemini/OpenAI evals, and PII in notes and filenames. | M | Add a redaction logger, a retention job (recordings and transcripts TTL), a consent/purpose table, India-region storage, and a policy against sending raw call audio to non-India vendors without a DPA and consent. |
| 5 | High | **Latency architecture.** Batch ASR and a non-streaming LLM; E2E phone-path p50/p95 never measured; Qwen runner p95 17.5 s non-stream. | L | Streaming Hinglish STT (e.g. Sarvam/Deepgram/Google streaming), a streaming LLM feeding TTS by clause, a turn-detector model, and a latency harness with p50/p95 SLO dashboards. |
| 6 | High | **Barge-in disabled and incomplete cancellation.** (`config.py:308`, `agent.py:3281`, `1058-1074`) | M | Full-duplex pipeline: VAD during TTS, cancel tokens propagated to LLM/TTS/transport, and a telephony `clear`. Use a framework that already does this. |
| 7 | High | **No content output guard / forbidden-claims validator.** Rules are prompt-only and truncated (`prompting.py:70-71`). | M | Post-LLM guard before TTS: numeric claims must match the price sheet/doc store; blocklist and classifier for returns guarantees, legal/tax/loan advice, and community/religion steering; a safe-fallback line plus escalation. |
| 8 | High | **No real-estate domain model.** No price-sheet source of truth, no structured qualification (budget in lakh/crore, BHK, purpose, possession, loan, decision-maker), no site-visit booking, no lakh/crore number normalization (STT or TTS). | M | Qualification schema + slot-filling FSM; a versioned price-sheet/inventory store with effective dates; a site-visit slot tool (calendar); a Hinglish number normalizer on both the STT and TTS sides. |
| 9 | High | **Single-box, 1-call, no backups, no alerting.** (`config.py:412`, TEN VAD and Whisper shared state, backup scripts `exit 0`, no CI) | L | Containerised stateless voice workers, managed Postgres with PITR in India, health checks + alerting (Sentry/Grafana), and CI running the existing test suites. |
| 10 | Medium | **Opt-out semantics.** Plain "no" is treated as DNC; WhatsApp STOP is reset by any later message; the AI WhatsApp send ignores `opted_in`; the voice path never sets `OPT_OUT`. | S | A distinct `OPT_OUT` intent with a Hinglish phrase set ("call mat karo", "number hatao"); a global DNC table checked by the voice gate, the WhatsApp send, and the CRM sync; re-opt-in only via an explicit keyword. |

Also noted (Medium): no cost tracking per component; no CRM connector; no hot-lead alerts; no automatic in-call escalation triggers; the ASR-confidence guard can never fire; the shortcut cache is write-only.

---

## 5. Reuse plan

| Component | Decision | Notes |
|---|---|---|
| `shared/pipeline.py` + `policy.py` deterministic-first pattern, `validation.py` | **Adapt** | Keep the pattern; rewrite the rules for real estate as declarative config; add an output content guard |
| `configs/knowledge/spaze_kalistaa_v1.json` + `real_estate.py` | **Adapt** | Keep the page-cited fact schema and advisor routing; replace the regex FSM with LLM + retrieval constrained to these facts |
| `PolicyVersion` (`planning/policy.py:226-272`) | **Reuse as-is** | Stamp every checkpoint decision |
| `postgres_call_queue.py` + `20260729_voice_call_queue.sql` | **Adapt** | Add DND result, attempt caps, consent FK, and calling-window checks |
| `holiday_calendar.py`, `is_within_time_window` | **Reuse as-is** (fix config source) | Single source for the 9–21 window |
| WhatsApp Cloud API module (`whatsapp-api.js`, templates, 24h window, error classification) | **Adapt** | Add location messages, real-estate templates, and an opt-in purpose record |
| Supervised execution / approvals (`supervised-execution.js`, `AgentPanel.vue`) | **Adapt** | Use for discount/negotiation escalation and NRI/complaint handoff; fix the capability-check gaps |
| Live monitor / intervene (`agent.py:4709-5096`, `useLiveCallMonitor.js`, `voice-monitor-wss.js`) | **Adapt** | Port the concept onto the new media framework; add PSTN warm transfer |
| Eval tooling (`planning/eval/`, `call_evaluator.py`, `tts_asr_regression.py`) | **Adapt** | New real-estate corpus; the LLM judge must run on India-region or approved vendors |
| Timing diagnostics (`agent.py:770-822`) | **Adapt** | Emit as OTel spans |
| `call_recorder.py` | **Adapt** | Encrypt, move to India object storage, add TTL, never serve statically |
| Voice core (`server.py`, `agent.py`, `vad.py`, `asr.py`, `aec_processor.py`, `tts/`) | **Rebuild** | Replace with LiveKit/Pipecat-style streaming full-duplex pipeline |
| Local MLX model servers (Gemma ASR/LLM, Qwen3-TTS) | **Rebuild** (dev-only reuse) | Not suitable for production concurrency or residency |
| Tata Smartflo transport | **Rebuild** | Disabled; replace with a SIP trunk |
| plv8 "CRM" | **Rebuild / wrap** | Keep as an operational store if desired; add CRM adapters |
| ProbLog planning evaluator | **Defer** | Useful for multi-day follow-up cadence later; not needed for v1 |
| launchd deploy tooling | **Drop** | Replace with containers + IaC |

---

## 6. Open questions only a human can answer

1. Which telephony provider and number series (140-xx promotional vs 160-xx service vs regular DID) will be used? Is the Tata account (and its UCC complaint history) being carried over?
2. Is India-only hosting (data residency) a hard requirement for all vendors, including the LLM, STT, TTS, and evals? Is the existing GCP DPA acceptable for Gemini evals of recordings?
3. Which CRM do the target builders/channel partners use (LeadSquared, Sell.Do, Salesforce, Zoho)? Which system is the source of truth for leads and site visits?
4. What is the source and format of consent from portal leads (99acres/MagicBricks/Housing)? Does it cover AI calls and recording?
5. What recording retention period and access policy are agreed with counsel?
6. Who owns price sheets and project docs? What is the approval workflow and update frequency (per project, per tower)?
7. Should the agent be a named persona with AI disclosure, or explicitly "AI assistant"? Which languages beyond Hinglish (Punjabi, Marathi…)?
8. What defines a hot lead and the escalation SLA? Who receives handoffs (on-call sales agents via phone, or supervisors via WhatsApp)?
9. What are the target concurrency and budget per call-minute (these drive the self-host vs managed vendor choice)?
10. Is multi-tenant (multiple builders/projects on one deployment) required at launch?
11. Is this codebase (owned by SaralWeb/PDN27) licensed for reuse in the new project?
