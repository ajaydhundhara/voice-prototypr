# Architecture

## Scope and design decisions

The first functional slice covers one project, Hinglish conversation, approved facts, structured qualification, visit requests/booking, and human handoff. Outbound campaigns, negotiation, payments, autonomous discounts, multilingual expansion, and long-horizon lead optimization are deferred.

Use a modular control plane and a separate voice worker. Avoid separate network services for every business module initially. Proposed implementation stack: Python for the API, policy evaluator, asynchronous jobs, and voice worker; PostgreSQL for durable state; a TypeScript supervisor UI; private object storage for documents and optional recordings. Framework and model selection remain open. This favors one shared policy implementation over copying the reference's Python/Node/plv8 split.

```mermaid
flowchart LR
    Caller[Browser or phone caller] <--> Media[Transport adapter]
    Media <--> Worker[Voice worker: STT, turns, LLM, guard, TTS]
    Worker <--> Control[Control plane: sessions, policy, tools]
    UI[Supervisor and policy editor] <--> Control
    Control <--> DB[(PostgreSQL)]
    Control <--> Objects[(Private documents and recordings)]
    DB --> Jobs[Outbox and job runner]
    Jobs <--> Integrations[CRM, WhatsApp, calendar adapters]
```

## Component ownership

| Component | Owns | Must not own |
|---|---|---|
| Voice worker | Per-call media, VAD/STT state, response generation, playback, cancellation | Sole copy of qualification, bookings, consent, or policy history |
| Control plane | Authenticated tenant context, session ownership, tools, qualification, policy publication | Provider-specific audio codecs |
| Policy module | Versioned rules and deterministic decisions at four checkpoints | Provider credentials or arbitrary executable tenant code |
| Knowledge module | Document approval, structured facts, provenance, effective dates | Treating retrieved text as instructions |
| Job runner | Leased work, retry scheduling, delivery reconciliation | New business authorization based only on an old queue entry |
| Integration adapters | Provider requests, status translation, webhook verification | Overriding suppression or declaring success without evidence |
| Supervisor UI | Policy editing, testing, review, takeover, outstanding tasks | Authoritative permission checks |

Share contract schemas between API and clients through generated definitions. Business modules own their tables; workers use authenticated commands rather than direct business-table writes. PostgreSQL transactions plus an outbox are sufficient initially; a message broker is not required.

## Voice execution

Each call owns isolated input buffers, recognition state, generation tasks, and playback queues. Process incoming audio during bot speech. Normalize transport audio once at the boundary using negotiated codec/rate metadata; never assume browser and telephone audio have equal formats.

STT partials may drive interruption detection and speculative reads. Only stable finalized input may authorize a side effect. The orchestrator proposes a typed response plan; code chooses permitted actions, validates extracted fields, and constructs grounded claims. Stream only complete, validated speech segments to TTS. Risky factual statements use controlled templates with authoritative values; open-ended model text is not sufficient evidence.

Increment a generation identifier on interruption or takeover. Cancel model and synthesis tasks, clear transport playback, and discard all late chunks with the old identifier. A provider lacking reliable playback clearing cannot pass the phone-pilot gate. Record generated, emitted, and acknowledged playback separately; emitted audio is not proof the caller heard it.

External actions that already committed are not undone by interruption. Query their recorded status before retrying or speaking a result. Worker restart may terminate an active media call; durable recovery does not promise seamless audio recovery.

## Knowledge and operational truth

Start with approved structured facts and keyword/category retrieval. Add semantic retrieval when document volume justifies it; retrieval must always filter by tenant, project, approval status, effective period, and revocation. Prices and availability come from structured authoritative records, not similarity search over old brochures.

Separate carpet, built-up, and super areas; proposed and operational amenities; estimated and registered possession information. Every spoken project claim carries internal source identifiers and applicable qualifiers. If sources disagree or cannot support the precise claim, create a clarification task and decline to assert it.

The operational database owns sessions, policy decisions, suppression, qualification observations, and workflow state. An external CRM owns only fields assigned to it in the integration mapping. For the prototype, local slots may be authoritative; when a calendar adapter is enabled, its booking confirmation is authoritative. Never operate two independent capacity ledgers for the same slots.

## Environments and deployment

Local development uses synthetic fixtures, disabled external delivery, and replaceable speech adapters. Local MLX remains an eligible development candidate; the audit alone does not establish model suitability or unsuitability.

Production requires private service networking, TLS, separate user/service credentials, managed database recovery, private object storage, health checks, rate limits, and tenant-scoped metrics. Choose region and vendor processing locations against the agreed data policy; do not infer a universal India-only legal requirement from the audit.

Scale voice workers by measured safe capacity. Refuse new sessions or route to an available human when saturated. Provider fallback must preserve language quality, data-processing restrictions, and policy enforcement. No unapproved fallback vendor may receive customer data.

## Proposed repository layout

```text
src/control_plane/      # API and business modules
src/voice_worker/       # media orchestration and speech adapters
src/policy/             # schemas, evaluator, safe response templates
src/integrations/       # telephony, messaging, CRM, calendar
apps/supervisor/        # policy management and conversation operations
configs/               # non-secret examples and synthetic project profiles
tests/                 # unit, contract, concurrency, replay, audio
docs/specs/            # this specification set
```

These directories are planned; no package manifests or runnable commands exist yet.
