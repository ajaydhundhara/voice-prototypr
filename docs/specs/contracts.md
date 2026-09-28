# Data and API Contracts

## Common rules

Every business record carries `tenant_id`, a UUID identifier, timestamps in UTC, and a revision where mutable. Tenant context comes from verified credentials and server-side membership, never from a model-provided argument. Validate composite tenant/resource ownership on all references. Store phone numbers in validated E.164 form; use tenant-scoped lookup tokens for deduplication, not last-ten-digit matching.

Commands use a versioned schema, `request_id`, `idempotency_key`, and `expected_revision` for state transitions. Same key and same payload returns the original result; same key with different payload returns `IDEMPOTENCY_CONFLICT`. Side effects require durable command records before provider execution.

## Minimum records

| Record | Required content and invariants |
|---|---|
| Project | Tenant, identity, timezone, approved source bindings, policy activation |
| Lead | Tenant-scoped contact identity; project interests as separate relations; CRM references |
| Qualification observation | Field, typed value, original phrase, turn evidence, confidence/unknown, confirmation, revision; corrections retain history |
| Contact authorization | Subject, purpose, channel, grant/withdrawal, notice version, evidence source/time, expiry if applicable |
| Suppression | Subject, tenant, channel scope, reason, effective time, evidence, explicit reauthorization reference |
| Knowledge document | Project, checksum, version, approval actor/time, effective interval, revocation, private object reference |
| Fact | Typed claim/value/unit, source/page, area/status qualifier, applicability and effective interval |
| Price sheet | Version, project/unit applicability, currency, integer amounts, base/all-inclusive label, included/excluded charges, validity |
| Session | Lead/project, transport, policy identity, phase, owner, ownership epoch, disclosure status, recording mode |
| Turn | Session sequence, transcript reference, confirmed observations, response plan, source references, playback status |
| Policy decision | Checkpoint, input/reference hashes, policy identity, allow/block/escalate/defer, reason codes, timestamp |
| Visit slot/booking | Authority, timezone, capacity/version; lead/project, confirmed date/time, provider reference, status |
| Handoff/task | Reason, owner, status, summary, unresolved topics, agreed deadline where known |
| External command/outbox | Operation, request hash/key, execution status, provider reference, attempts, lease/fencing token, next retry |

Budget schema: `currency=INR`, optional `min_paise` and `max_paise`, with minimum <= maximum. BHK is structured separately from study/servant-room preferences. Purchase timeline, desired possession date, and visit time are separate fields. Unknown and declined values must remain distinct.

## Command flow contract

These are proposed API names, not existing endpoints. All are tenant scoped under `/v1` and require authenticated roles or bounded worker capabilities.

| User/runtime action | Command | Input | Validation and resulting state |
|---|---|---|---|
| Start browser conversation | `POST /sessions` | project, transport, client request key | Enabled project and published policy; returns session and short-lived media authorization |
| Record disclosure | `POST /sessions/{id}/disclosure` | notice version, playback acknowledgment, response evidence | Bound media worker; no fabricated completion; opens ACTIVE only if requirements met |
| Capture/correct qualification | `POST /leads/{id}/observations` | field, value, evidence turn, confirmation, expected revision | Typed value and session/project binding; appends observation and updates projection |
| Retrieve an answer | `POST /knowledge/query` | project, topic, optional unit | Approved active sources only; returns evidence and freshness, never an implicit permission to speak |
| Propose/execute a tool | `POST /sessions/{id}/commands` | command type, typed arguments, expected revision, idempotency key | Current ownership and policy gate; returns rejected/pending/succeeded/unknown, with reason |
| Take ownership | `POST /sessions/{id}/takeover` | expected ownership epoch, reason | Supervisor capability; increments epoch, revokes bot capability and cancels playback |
| Return ownership | `POST /sessions/{id}/release` | expected ownership epoch, reason | Human owner/supervisor; bot resumes only after current context/policy checks |
| Publish policy | `POST /policies/{id}/publish` | version, expected activation revision, evaluation report reference | Publisher role, approved immutable candidate; atomic activation and audit event |

Allowlisted tool types: `find_visit_slots`, `book_visit`, `cancel_visit`, `send_project_material`, `request_handoff`, `schedule_callback`, and `record_opt_out`. Each has a distinct schema and action scope. The model cannot choose arbitrary URLs or raw provider payloads.

Example booking proposal:

```json
{
  "schema_version": 1,
  "request_id": "request-123",
  "idempotency_key": "session-123:confirmed-visit-1",
  "expected_revision": 7,
  "command_type": "book_visit",
  "arguments": {
    "slot_id": "slot-456",
    "slot_version": 3,
    "confirmation_turn_id": "turn-12"
  }
}
```

Identifiers above are illustrative. The service derives tenant, project, lead, and worker permissions from the authorized session. A successful result includes `booking_id`, `confirmed_start_at`, timezone, and authoritative reference. Pending/unknown results never authorize “your visit is booked.”

Error shape: `{code, message, retryable, request_id, current_revision?}`. Codes include `POLICY_BLOCKED`, `STALE_REVISION`, `SLOT_UNAVAILABLE`, `SOURCE_EXPIRED`, `CONSENT_REQUIRED`, `OWNERSHIP_LOST`, `PROVIDER_UNKNOWN`, and `IDEMPOTENCY_CONFLICT`. Logs expose stable codes, not private payloads.

## Consistency and failure semantics

**Booking:** local capacity allocation and booking insertion occur in one transaction with a capacity lock/constraint. External booking uses a stable provider key where supported. On timeout, mark `UNKNOWN` and reconcile before retry. Without provider deduplication or a status lookup, require human reconciliation instead of blind rebooking. Failed notification does not cancel a successful visit.

**Opt-out:** serialize withdrawal against dispatch authorization for the same subject. Commit suppression, cancel pending marketing work, and append audit/outbox events atomically. Recheck suppression immediately before external submission. A request already accepted by a provider may be impossible to recall; attempt cancellation and preserve its status. CRM synchronization lag must never reopen local eligibility.

**Outbound:** reserve an attempt and line capacity atomically at dispatch, with a single authoritative schedule policy. Count a provider-submitted or ambiguously submitted attempt; do not count a purely local preflight rejection. Use lease fencing so expired workers cannot dispatch. Unknown provider acceptance requires reconciliation, not automatic redial. Recheck all eligibility after every wait/retry.

**Events:** envelope fields are `event_id`, `schema_version`, `tenant_id`, `aggregate_id`, `aggregate_revision`, `occurred_at`, `recorded_at`, `trace_id`, and payload. Delivery is at least once. Consumers deduplicate event IDs and reject stale projection revisions. Persist webhooks durably after signature/replay validation before acknowledging them. Late provider events may enrich evidence but cannot reopen a terminal session or clear suppression.

**Ownership:** every bot action carries the current ownership epoch. Takeover invalidates pending bot work; both media and tool execution reject stale epochs. Human approval binds to action type, arguments hash, source/policy version, and expiry. Changed facts require a new approval.

## Integration and privacy contracts

CRM mapping explicitly defines field owner, external name/type, null semantics, direction, conflict rule, and identity key. Separate contact, project interest, visit, outcome, and consent records. Start with a fake adapter; choose one production CRM after discovery.

WhatsApp adapters check purpose authorization, suppression, applicable provider messaging-window/template requirements, and approved media at dispatch. Template identifiers are configuration, not model output. Supervisor alerts omit unnecessary PII and link to authenticated detail views. WhatsApp replies cannot authorize approvals unless sender identity, role, and action binding are verified.

Recording access requires authorization and short-lived access URLs. Raw transcripts and recordings are restricted data, not ordinary logs. Production requires explicit retention settings per data class; no silent unlimited retention. Deletion covers objects, database content, derived indexes, caches, and vendor copies under agreed processing terms. Backup retention and legal holds must be documented; recovery must reapply deletion tombstones before serving restored data. Retain minimal pseudonymous audit evidence where permitted.
