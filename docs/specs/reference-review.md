# Reference Review and Reuse Decisions

## Scope and evidence

Reviewed the local `chat-handoff.txt`, `realestate-voice-agent-audit.md`, and repository guide. Reference reads were limited to named audit files under `../sales-agent`; selected sections were inspected, not the complete repository. No reference code, credentials, environment files, customer recordings, or customer datasets were modified or copied.

Paths below are relative to `../sales-agent`. The audit's abbreviated knowledge path was resolved using `real_estate.py`'s explicit `KNOWLEDGE_PATH`; no broad repository scan was needed.

| Inspected source | Observed contract | Decision |
|---|---|---|
| `sw-agent/policy_v1.md`, especially Deterministic vs LLM Boundary and Human Handoff Contract | Policy controls actions; phrasing is delegated; promises become tasks | Adapt these boundaries, not B2B retailer routing |
| `sw-agent/agent_policy/sales/execution/shared/pipeline.py:190-335` | Allowed actions computed before model output validation; outcomes and timings recorded | Adapt the turn pipeline; add guarded speech segments and durable commands |
| `sw-agent/agent_policy/sales/execution/shared/validation.py:299-428` | JSON/schema/action and length validation; no source-backed claim validation in this function | Rebuild content guard as an explicit contract |
| `sw-agent/agent_policy/sales/planning/policy.py:226-272` | Policy name, hash, rule-set version, code revision, timestamp | Adapt identity; hash resolved config and record publication/activation |
| `sw-agent/agent_policy/sales/execution/voice/real_estate.py:1-225` | Closed-world facts; commercial questions deferred; visit preference stays in session summary | Adapt fact grounding; replace workflow and persistence |
| `sw-agent/agent_policy/sales/configs/knowledge/spaze_kalistaa_v1.json` | Page citations, brochure disclaimer, proposed infrastructure and super-area qualifiers | Adapt schema; add approval, validity, revocation and typed claims |
| `sw-agent/tests/test_real_estate_browser_policy.py` | Tests explicitly expect brochure grounding and session-only visit capture | Use as scenario inspiration; new booking tests must assert durable confirmation |
| `whatsapp-bot/backend/specs/agent1/deployment_topology_v1.md` | Backend owns canonical state; remote runtime does not self-authorize | Retain logical ownership; deployment document is a target, not proof of current hosting |
| `whatsapp-bot/backend/sql/migrations/20260729_voice_call_queue.sql:1-340` | Job/attempt/event/outbox records, authorization evidence, leases, idempotency and constraints | Adapt relational queue design without legacy CRM schema dependencies |
| `sw-agent/postgres_call_queue.py` (targeted symbol/SQL search) | Lease recovery, SKIP LOCKED selection, attempt updates, outbox operations | Investigate behavior through new concurrency tests before any port |
| `whatsapp-bot/backend/helpers/supervised-execution.js:1190-1235,2180-2235` | Messaging window lookup; execution markers; runtime ownership check | Adapt concepts; current provider rules and full authorization need separate validation |
| `whatsapp-bot/backend/routes/transports/whatsapp/whatsapp-api.js:373-412` | Meta signup, optional data-localization setting, encrypted stored token | Keep an adapter boundary; signup/BSP details are not portable defaults |
| `sw-agent/config.py:300-315,360-375` | Barge-in defaults off; telephony hard-disabled | Do not inherit these runtime defaults |
| `sw-agent/agent.py:1038-1078,3270-3295` | Interruption checked before/after engine call; inbound queue skipped while TTS active when barge-in disabled | Require end-to-end cancellation and full-duplex input in new design |

A second read-only review on 2026-10-12 covered `whatsapp-bot/backend` for the CRM backend: its `specs/` notes, `server-requirements.md`, `server-todo.md`, `known-issues.md`, and the outline of `helpers/supervised-execution.js`, `helpers/agent-automation.js` and `routes/transports/whatsapp/`. What was adopted and what was not is recorded in [crm-backend.md](crm-backend.md#lessons-from-the-earlier-backend). Nothing was copied.

A third read-only review on 2026-10-18 covered `../sales-agent/Reverse Engineering/`: architecture notes on all three earlier repositories (`swchat`, `whatsapp-bot`, `sw-agent`), produced while testing the REA reverse-engineering tool, following its `READING-PLAN.md` but without editing it. The scorecards and raw evidence were not read. Concepts judged worth bringing here, beyond those already in the CRM specs: rollout of AI policies as disabled, shadow or enabled; evaluation cases cut at a point in time and scored on over- and under-pursuit, looping, premature close and missed handoff, with assertions graded by severity; a reason recorded for every fallback from a model's turn; append-only tables enforced by the database rather than by convention; a guard that refuses to run destructive tests against anything but the test database; read-only investigation commands; call orchestration with calling hours, holidays, kill switches and fair dispatch across workspaces; a profile safety check before services start; and identifying WhatsApp contacts by Meta's business-scoped user ID as well as by phone number. Nothing was copied.

## Mismatches and classification

Classification: **missing/incomplete contracts for the new domain**, with **reference behavior incompatible with the target**. This is a new project architecture task, not an established frontend or backend regression. There are no implementation files or scenario tests in this repository yet.

Key gaps: a requested visit is not a booking; valid JSON is not a verified claim; a received lead is not evidence for every future contact purpose; a policy snapshot is not current dispatch authorization; a transport interruption flag is not cancellation of all queued audio.

The audit is useful direction, but some conclusions need qualification. Framework choice alone does not establish transfer/answering-machine capability. A small local model is not disqualified without task evaluation. India hosting is a product/data-policy decision pending verified requirements. A static brochure citation is not current price or availability evidence.

## Documentation changes and implementation boundary

Create specifications only in this repository's `docs/specs/`. Leave `../sales-agent`, the supplied handoff/audit, and `AGENTS.md` unchanged. The implementation plan and tests are in [delivery-plan.md](delivery-plan.md); source changes are deferred to the next work phase. Draft architecture is complete enough for review, while production implementation remains dependent on the listed provider, data, and operational decisions.
