# Browser Voice Plane

Status: implemented as a self-contained harness; fake mode and the local Gemma and Qwen servers verified locally, the full live path (LiveKit Cloud, hosted LLM) not yet run or benchmarked. Setup and commands are in the [README](../../README.md).

## Purpose

Prove the speech path before building the real-estate policy runtime: natural Hinglish input from a remote browser, final transcription, short spoken replies, and interruption. Property facts, qualification, bookings, telephony, CRM, WhatsApp, durable storage, and multi-session scaling are out of scope; they follow the [browser prototype task plan](browser-prototype-plan.md).

## Pipeline and decisions

Browser microphone → LiveKit Cloud → Silero VAD (per session) → local Gemma ASR on completed utterances → hosted OpenAI-compatible LLM (streaming) → speech segment validation → local Qwen3-TTS (streaming) → LiveKit Cloud → browser playback.

Both local models run in this repository: Gemma 4 through the public `mlx_vlm.server` (`scripts/run-asr`), and Qwen3-TTS through `voice_plane.tts_server` (`scripts/run-tts`), a server written for this harness on `mlx-audio`. They use a separate `.venv-models` environment. Nothing is imported or copied from the reference project.

| Area | Decision |
|---|---|
| Worker | Python LiveKit Agents on the Mac; one active session |
| Browser | TypeScript + LiveKit browser SDK; desktop Chrome |
| Access | Optional operator-issued access code exchanged for an HttpOnly cookie (without a code, the page obtains the cookie itself); temporary Cloudflare Quick Tunnel for HTTPS |
| Turn boundaries | One endpointing path on Silero probabilities: 300 ms pre-roll, 150 ms minimum speech, 600 ms trailing silence, 30 s maximum, 200 ms contiguous speech for barge-in, raised to 700 ms while the agent speaks; shorter speech that ends while the agent is still speaking is a backchannel ("हम्म", "हां जी") and is dropped without a turn |
| Replies | Latest six exchanges; at most two sentences and 80 words; each sentence validated before synthesis |
| Interruption | Generation fence first, then playback clear, then cancellation of LLM/TTS; late output discarded; no automatic replay |
| Storage | In-memory conversation; no raw audio or transcripts in logs. Opt-in local call records (`CALL_RECORDS_DIR`) keep transcripts, timings, token use, and machine load for review: owner-only files, pruned after `CALL_RECORDS_DAYS` (default 7), deletable per call |
| Fallback | No automatic vendor fallback |
| TTS voice | Cloned from an operator-supplied Hindi reference recording in `voices/`; Qwen3-TTS Base has no preset voices and does not list Hindi among its ten languages |

## Behavior added after review (2026-09-28)

- **Continued speech is carried, not dropped.** If the caller resumes before hearing any reply, the unanswered transcript (or, if recognition had not finished, the audio) is prepended to the next turn.
- **Replies without final punctuation are spoken.** A normally finished stream's final clause is terminated with `.` or `।`; streams cut off by `finish_reason: length` or ending without `stop`/`[DONE]` raise instead.
- **Latency is measured where the user hears it.** See "Measuring latency" in the README.
- **Worker reconnects restart capture** from existing subscriptions, including when the browser rejoins while cleanup is still pending.
- **TTS failures fail one request.** Only a stall, dropped connection, or missing `done` blocks further synthesis for the session, because Qwen may still be computing.
- **History records only speech that began playing.**
- **Access-code attempts are limited per client**, and `/internal/*` is refused for requests arriving through the tunnel.

## Known limits

- Recognition is batch per utterance, so no partial transcripts; response latency includes the full 600 ms trailing silence plus Gemma's whole-utterance time. The earlier p50 < 1.0 s target is not assumed to be reachable on this path.
- Speech-end time is estimated from audio duration and excludes VAD inference lag, so reported latencies are slight underestimates.
- Barge-in cancellation stops local synthesis at the next streamed chunk. Measured locally: the next reply's first audio 0.22–0.24 s after cancelling a long sentence (it was 5.7 s when the server ran synthesis to completion).
- Measured locally with a synthetic voice: first TTS audio about 0.2 s, synthesis about 2× real time; Gemma transcription about 1.1 s warm and about 4 s on the first request.
- No semantic turn detection or AI-disclosure completion enforcement. TTS text normalization (numbers, rupee amounts, acronyms to Devanagari) exists since 2026-09-29 but is rule-based; unusual formats still reach the TTS as written.
- Qwen3-TTS has no Hindi training. Deterministic decoding, Devanagari text, and number words made measured output consistent and intelligible (2026-09-29), but accent quality remains limited; a Hindi-trained TTS is the long-term fix.
- The conversation interface is text in, text stream out; the policy runtime will need structured response plans and tool results.
