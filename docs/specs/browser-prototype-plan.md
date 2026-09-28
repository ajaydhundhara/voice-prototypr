# Browser Prototype: Ordered Task Plan

Status: planned next milestone; not started. The speech path was first built as an isolated harness, the [browser voice plane](browser-voice-plane.md); this plan builds the property conversation on top of it.

## Prototype outcome

A user opens a local browser page, starts a microphone session, hears an AI disclosure, and talks naturally in Hinglish about one synthetic property project. The assistant answers from approved facts, captures and confirms qualification, handles interruptions, and saves a visit request or human follow-up request. A session review shows the transcript, captured fields, sources, policy decisions, and outcome.

Scope: one development tenant/project, one active voice session, local durable storage, no retained raw audio, and no external business side effects. A visit request is not a booking. Telephone calls, WhatsApp/CRM delivery, calendar booking, full supervisor takeover, document-upload pipelines, and a graphical policy editor belong to subsequent milestones.

Use file-based versioned project/policy configuration initially. This must still be validated, immutable once used, and traceable in session history. Simulated integrations must be visibly labeled.

## Ordered tasks

Complete tasks in this order. Each completion criterion is a checkpoint before moving on; add relevant tests with the behavior rather than postponing all testing until the end.

### 1. Freeze the prototype contract and fixtures

- Define the synthetic project, allowed facts, unavailable facts, disclosure, qualification fields, and allowed outcomes.
- Define typed session, transcript, observation, response-plan, policy-decision, and follow-up-request schemas.
- Write fixtures for a successful enquiry, ambiguous budget, interruption, opt-out, missing price, and human request.
- Record configurable choices separately from hard policy invariants.

**Done when:** every screen field and spoken promise maps to a defined record or outcome; fixtures contain no real customer information.

### 2. Scaffold the local development environment

- Create the Python control-plane/voice-worker packages, browser client, dependency manifests, and development configuration.
- Establish PostgreSQL migrations, a synthetic seed command, environment examples, and health checks.
- Bind development services to loopback; use a development session identity and server-derived tenant/project scope. Keep provider credentials server-side.
- Document exact install, start, reset-test-data, and test commands once verified.

**Done when:** a clean setup starts the browser, backend, and database and reports useful errors for missing configuration. No provider account is needed yet.

### 3. Prove browser audio and choose the speech path

- Build a minimal microphone capture and playback harness before investing in the complete UI.
- Define adapter interfaces for streaming STT, model responses, and cancellable TTS; include deterministic fakes.
- Evaluate an available local or approved hosted speech path against the same Hinglish fixture set. Verify current capabilities before selecting dependencies/providers.
- Check project-name pronunciation, lakh/crore recognition, audio format handling, first audio delay, and synthesis cancellation.
- Record the selected development stack and its limitations in a decision note. If credentials/hardware are missing, keep fake-adapter work moving, but leave real-voice acceptance incomplete.

**Done when:** one real microphone utterance produces a transcript and an audible synthesized reply, with timings and no stored raw audio. This harness is a technical test, not the product assistant.

### 4. Implement durable session state

- Add sessions, turns, observations, policy identities/decisions, and follow-up requests.
- Implement session start/end, ordered event append, reconnect/readback, expected revisions, and duplicate-request handling.
- Keep qualification separate from session phase and user interest; distinguish unknown, declined, and confirmed values.
- Define local transcript retention and a session-delete action; normal logs contain identifiers and timing, not transcript bodies.

**Done when:** restarting the backend preserves completed turns and requests; duplicate submissions do not create duplicate records. Restarting need not resume live audio seamlessly.

### 5. Build the policy evaluator and grounded answer layer

- Load schema-validated, versioned policy and project facts; stamp their identities on sessions and decisions.
- Implement disclosure gating, input intent checks, allowed actions, output validation, and tool authorization.
- Use controlled templates for prices, area types, possession, and other factual claims. Missing/expired/revoked facts route to a follow-up request.
- Enforce no unsupported returns claims, discriminatory screening, or personalized legal/tax/loan advice.
- Check every speech segment, including deterministic and fallback responses, before it reaches TTS.

**Done when:** text fixtures demonstrate grounded answers, preserved qualifiers, and blocked prohibited claims with readable reason codes.

### 6. Implement the conversation flow in text mode

- Build disclosure -> enquiry -> question answering/qualification -> next step -> closing.
- Extract and confirm budget, BHK, location, purpose, purchase timeline, possession preference, loan need, decision-maker participation, and visit preference without requiring every field.
- Normalize explicit Hinglish amounts to integer paise, preserve original phrases, and clarify ambiguous amounts/dates.
- Treat corrections as new observations. Handle silence/unclear input with bounded clarification and an exit path.
- Save visit and human-follow-up requests through authorized idempotent commands.

**Done when:** the complete prototype conversation works through a text test client, and no reply claims a booking or external message was completed.

### 7. Connect the full voice conversation

- Join browser audio, streaming recognition, turn endpointing, the tested conversation flow, validated speech segments, and streaming playback.
- Negotiate formats and bound queues; finalized input authorizes actions, while partial input may support interruption detection.
- Track disclosure playback acknowledgment and distinguish generated, emitted, and played response content.
- Handle microphone refusal, no input device, browser audio restrictions, disconnects, and provider errors with visible recovery states.

**Done when:** the text-tested scenario works through microphone and speaker with real STT/TTS; qualification cannot start before the mandatory opening completes.

### 8. Make interruption and cancellation reliable

- Continue capturing caller audio while the assistant speaks.
- On detected interruption, increment the generation identifier, cancel model/TTS tasks, clear browser playback, and reject late obsolete chunks.
- Preserve any already-committed request and reconcile its status before speaking again.
- Verify that speaker echo does not repeatedly trigger false interruptions; document headset and speaker behavior.

**Done when:** interruptions during generation, synthesis, and playback all stop stale output; the caller's new utterance becomes the next turn. An interrupted disclosure remains incomplete until replayed successfully.

### 9. Complete opt-out and follow-up behavior

- Distinguish “no” to a question, declining the current pitch, and explicit contact withdrawal.
- Persist tenant-scoped suppression, stop further pitching, and block future simulated outreach eligibility until explicit reauthorization.
- Save visit preference and human-request tasks with evidence, status, and unresolved questions. Do not invent a human availability or callback deadline.
- Show follow-up requests as pending, with no implied calendar or delivery integration.

**Done when:** opt-out survives restart, ordinary conversation does not clear it, and repeated request submission remains idempotent.

### 10. Build the usable browser interface and session review

- Provide start/end, microphone state, listening/thinking/speaking indicators, connection errors, and a clear synthetic-demo label.
- Show the current transcript and a compact qualification summary with corrections.
- Add a session review containing outcome, saved requests, cited facts, policy version, and expandable decision/timing details.
- Keep diagnostics in a separate review panel so ordinary conversation remains simple.

**Done when:** someone unfamiliar with the implementation can complete and review an enquiry without using terminal logs. Refresh restores persisted session history without silently opening the microphone.

### 11. Run the prototype acceptance suite

- Automate text/policy fixtures and database/session idempotency tests.
- Cover existing scenarios P01, P03–P09, P15, and P17 from the delivery plan. For P02, verify the prototype's recording-disabled behavior; consent-based recording remains deferred.
- Test policy-version pinning and fact revocation in the file-config workflow; full publication/rollback UI acceptance remains deferred.
- Run manual microphone tests for Hinglish, corrections, interruptions, silence, disconnect, restart, and provider failure.
- Report latency from end of caller speech to browser playback, with cold/warm and failed turns identified. Do not count filler speech as a substantive answer.

**Done when:** critical behavior tests pass, a real-audio test report exists, and failures/limitations are explicit. The handoff's p50/p95 goals remain targets until measured; browser results do not establish phone performance.

### 12. Package the demo and next-stage backlog

- Write a short demo script and verified setup/troubleshooting instructions.
- Include synthetic reset instructions, sample policy/project configuration, the acceptance report, and measured latency.
- Record unresolved speech-quality issues and prioritize booking, policy administration, supervisor ownership, and production adapters for the next milestone.

**Done when:** the prototype can be reproduced from documented setup and demonstrated end to end, with no external business side effects.

## Progress checkpoints

| After task | Reviewable result |
|---|---|
| 3 | Real browser audio feasibility and development speech-stack decision |
| 6 | Durable, policy-controlled conversation working in text |
| 8 | Working voice assistant with barge-in |
| 10 | Usable browser prototype and review screen |
| 12 | Tested, documented, reproducible demo |

The immediate next implementation task is Task 1. Provider choice is resolved through Task 3; real project documents and production integrations are not prerequisites for the synthetic prototype.
