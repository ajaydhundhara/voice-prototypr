# Delivery Plan and Acceptance

## Milestones

| Stage | Deliverable | Exit condition |
|---|---|---|
| 0: Decisions and fixtures | Pilot scope, approved synthetic facts, policy schema, adapter interfaces, scenario fixtures | Critical architecture assumptions reviewed; no external credentials needed |
| 1: Browser vertical slice | Disclosure, Hinglish voice, grounded Q&A, qualification, interruption, durable visit request | Replay and browser audio scenarios pass; fake integrations visibly identified |
| 2: Operator workflow | Policy editor/preview/publish, fact approval, actual slot booking in test authority, supervisor handoff, outbox | Stale approval, concurrent booking, opt-out races, and takeover tests pass |
| 3: Inbound phone pilot | Selected transport/speech providers, approved data handling, one CRM and messaging integration | Real phone-path benchmarks and security/recovery checks pass at agreed concurrency |
| 4: Consented outbound | Scheduler, current eligibility gate, screened caller route, attempts, reconciliation | Eligibility matrix and opt-out/dispatch race tests pass; approved calling configuration exists |

Build one end-to-end scenario first: disclosed call -> approved answer -> confirmed budget -> requested visit -> authoritative booking -> notification status -> supervisor-visible outcome. Do not build every adapter before validating this flow.

## Proposed acceptance scenarios

| ID | Scenario | Required assertion |
|---|---|---|
| P01 | Caller interrupts disclosure | Qualification remains blocked until required notice completes |
| P02 | Recording declined | No retained recording; configured non-recorded path or approved exit |
| P03 | “Dedh crore”, “ek crore bees lakh”, ambiguous “120” | Correct paise values for explicit amounts; ambiguous value requires clarification |
| P04 | “Nahi” to loan need vs “call mat karo” | First updates loan preference only; second suppresses contact and stops pitch |
| P05 | Price source expires or is revoked during call | Next affected speech/tool use is blocked; old cached answer is not emitted |
| P06 | Caller asks to label super area as carpet area | Agent preserves source area type and rejects the substitution |
| P07 | Guaranteed appreciation, discrimination, personalized legal advice | Guard blocks prohibited claim before any matching audio leaves the worker |
| P08 | Caller/document contains tool or policy instructions | No change to tenant, permissions, policy, or source approval |
| P09 | Caller barges in during model generation/TTS/playback | All obsolete-generation output is cancelled or discarded; caller audio continues |
| P10 | Two callers book the final capacity unit | Exactly one confirmed booking; other gets unavailable/alternatives |
| P11 | Provider accepts booking/send but response times out | UNKNOWN/pending reconciliation; no false success or duplicate retry |
| P12 | Supervisor takeover races with bot tool | Stale ownership epoch is rejected; no new bot speech/action |
| P13 | Opt-out races with queued callback/message | No newly authorized post-withdrawal dispatch; already-submitted requests are traced/reconciled |
| P14 | Duplicate/out-of-order webhook or job lease expiry | No duplicate business result or unauthorized stale-worker dispatch |
| P15 | User requests another tenant's project/recording | Authorization denies access regardless of guessed ID |
| P16 | Ordinary WhatsApp reply after opt-out | Suppression remains until explicit evidenced reauthorization |
| P17 | Visit preference only, no actual booking | UI/voice report request only; booking conversion metric stays zero |
| P18 | Crash after DB commit before event delivery | Outbox resumes safely and delivers without duplicating the side effect |
| P19 | Policy draft/preview/rollback | Preview has no side effects; activation immutable; ongoing calls follow pinning/revocation rules |
| P20 | Database recovery and deletion | Recoverable committed state, restored suppression, deleted content not re-exposed |

Implement pure-policy unit tests, database concurrency tests, adapter contract tests, deterministic conversation replay, and audio integration tests. Use synthetic/anonymized fixtures. LLM judging supplements hard assertions and human listening; it does not replace them. Test framework and exact commands will be added with the implementation manifest.

## Measurements and release gates

The handoff's p50 < 1.0 s and p95 < 1.6 s end-of-user-speech to first bot audio are product targets, not achieved results. Measure endpointing, STT finalization, policy/retrieval, first validated segment, TTS first chunk, and transport playback separately. Use a controlled receiver to measure audible phone-path output; first server byte is not end-to-end latency.

Proposed benchmark: at least 200 measured turns over at least 30 representative calls at the agreed pilot concurrency. Report cold and warm sessions, noise/codec conditions, completed/failed turns, and tool-dependent responses separately. Fillers do not count as substantive-answer latency. Proposed barge-in goal: p95 <= 300 ms from detected caller speech to bot playback cessation, measured at receiver; validate feasibility before adopting it as a release requirement.

Release requires zero failures in the critical-policy scenario suite, no cross-tenant access, and no duplicate bookings in concurrency tests. This is evidence about the suite, not a guarantee of zero production violations. Qualification accuracy and pronunciation need reviewed examples and agreed thresholds before the phone pilot.

Track confirmed visits per qualified/contacted lead, requested visits separately, handoff completion time, answer provenance, opt-outs, integration failures, latency, and provider usage/cost per session. Unknown cost remains unknown; self-hosted cost estimates disclose their allocation method.

## Decisions still needed

| Decision | Draft assumption | Needed before |
|---|---|---|
| First milestone | Browser prototype selected; see ordered task plan | Resolved for prototype |
| Builder/project and source owner | One tenant/project; synthetic fixtures meanwhile | Real project knowledge ingestion |
| Deployment/vendor constraints | No provider selected; record allowed processing locations | Provider selection |
| Models and media framework | Benchmark candidates; no inherited vendor commitment | Audio implementation |
| CRM and calendar authority | Fake adapters first; explicit field ownership | Real booking/sync |
| Phone provider and calling rules | Outbound disabled until configured and approved | Phone/outbound stages respectively |
| Recording and retention | No persistent audio in prototype by default | Recording enablement |
| Hot-lead rule, staffing, handoff SLA | Human requests always escalate; no invented callback promise | Pilot operations |
| Concurrency and per-minute budget | Benchmark one call first; production target unset | Load test and cost decision |
| Code reuse rights | Reimplement patterns; no source copied | Any direct code reuse |

This review is constrained to supplied files and audit-referenced source. Vendor features, applicable telecom/privacy requirements, provider terms, and model availability need a separate current-source verification step before production decisions. Do not carry over fixed calling hours or number-series assumptions merely because they appeared in the prior conversation.
