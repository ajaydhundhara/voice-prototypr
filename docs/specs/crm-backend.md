# CRM Backend: Development Plan

Status: proposed plan, 2026-10-12. Nothing in it is implemented. It turns the control plane of [architecture.md](architecture.md) into a build plan for the CRM backend and adds the agent layer that works alongside salespeople. Where [contracts.md](contracts.md) already defines a rule (idempotency, outbox, ownership, error shape), this plan uses it and does not restate it. It also takes direction from the earlier `whatsapp-bot` backend, which ran supervised AI sales conversations over WhatsApp and voice; what was taken and what was left is in [Lessons from the earlier backend](#lessons-from-the-earlier-backend). Eleven screens were then drawn to test the plan against what a salesperson would use; what they showed was missing is in [Screen check](#screen-check). Two companion specifications carry the detail: [crm-api.md](crm-api.md) lists every route, and [crm-ui.md](crm-ui.md) describes every screen.

Assumptions carried in, to be confirmed: tenants are property developers (pilot: ATS HomeKraft); an opportunity is one contact and one project; calls stay in the browser; WhatsApp is the only messaging channel; the voice agent stays on real estate. The web app is planned separately, after the backend can run the first journey through its API.

## What the backend holds

| You listed | What it needs to become |
|---|---|
| Users | Workspaces (tenants), users, memberships and roles, sessions, API tokens, audit log |
| Contact lists | Contacts, their phone and WhatsApp numbers, consent records, a do-not-contact list, duplicate detection |
| Multiple projects | Projects with published versions of their facts (today's `project.yaml`), call scripts, and approved materials such as the brochure |
| Call history, transcription | Conversations with ordered turns, the pinned project and script versions, outcome, summary, and the raw engine events |
| Chat against contacts, chat history | WhatsApp threads: messages in and out, templates, delivery status, the webhook log |
| Voice agent connects to the backend | An internal API for the worker: fetch the compiled call, post events, request actions, end the call |

Missing from the list, and needed before the first journey works:

| Missing piece | Why it cannot wait |
|---|---|
| Enquiries | Where a contact came from, with consent evidence. It answers "how did you get my number?" and is the start of every opportunity |
| Opportunities, pipeline stages, stage history | A contact list has no notion of progress; the salesperson's main screen is the pipeline |
| Tasks and appointments | Callbacks, visit requests and "the sales team will contact you" all land here. Without them the agent's promises have no owner |
| Actions, outbox, background jobs | What executes a promised brochure send, retries it, and records whether it arrived |
| Webhook intake | WhatsApp reports delivery only by webhook; losing one loses the status |
| Files | Brochures now, recordings later, in private storage |
| Domain events and a live stream | So the UI sees a transcript, a delivery tick or a new suggestion without polling, and so automation and agents can react |
| Agent runs and a suggestions inbox | The record of what every AI step read, proposed and cost, and the queue where a person approves it |
| Search | By name and phone from day one; across transcripts and chats soon after |
| Tags, read state and contact counters | Salespeople label contacts and calls freely; the unread badge and the per-contact counts must come from the server, not be worked out in the browser |
| Ad sources | Many enquiries will arrive as a first WhatsApp message from a Click-to-WhatsApp ad; the ad has to map to a project |
| Who the AI may work on | Separate from who is speaking right now: whether the AI is allowed to act on this contact at all, and a way to take work back from it |

Left for later: lead feeds from property portals and ads, unit inventory and cost sheets, booking and collections, channel partners, telephony, reports beyond funnel counts, notifications by email or push.

## Architecture

One FastAPI application (a modular monolith), one background worker process, PostgreSQL, private file storage, and the existing voice worker as a separate process. No message broker and no separate API gateway product: the FastAPI app is the gateway, with a reverse proxy in front of it for TLS when it is deployed.

```text
Web app ──────────────┐
Voice worker ─────────┤                         ┌─ PostgreSQL (data, jobs, events)
WhatsApp webhooks ────┼──► CRM API (FastAPI) ───┤
AI agents over MCP ───┘         │               └─ File storage (brochures, recordings)
(later)                         │
                         Background worker ──► WhatsApp Cloud API
                         (outbox, jobs,    ──► LLM provider
                          agent runs)
```

The API has four surfaces, separated by who calls them and how they authenticate:

| Surface | Caller | Authentication |
|---|---|---|
| `/v1/...` | The web app, acting for a signed-in user | Session cookie; role and record checks on every route |
| `/internal/v1/...` | The voice worker | A short-lived token scoped to one conversation |
| `/webhooks/...` | WhatsApp, later telephony and lead feeds | Provider signature; stored before acknowledging |
| `/mcp` (later) | AI clients acting for a user | OAuth, with the user's own permissions |

Code layout: a new package `src/crm/` beside `voice_plane` and `policy_plane`, with one sub-package per module (identity, catalog, crm, conversations, actions, channels, agents, platform), migrations in `migrations/`, tests in `tests/crm/`.

Stack: Python 3.11+, FastAPI and Pydantic (already used), SQLAlchemy 2 with Alembic, PostgreSQL 17 or newer, `pg_trgm` for name search, the provider's official SDK for the agent layer. Jobs run from a Postgres table with leases, as contracts.md specifies. A durable-workflow engine is not needed at the start, because a pending approval is a row waiting for a decision, not a paused process; if multi-day, many-step workflows appear, DBOS (a library that checkpoints workflows in Postgres) is the natural step up, and Temporal is heavier than this needs.

## Conventions

- **Tenancy.** `tenant_id` on every business row; foreign keys include it; unique indexes are scoped by it. Row-level security is enabled and forced on every tenant table. The application connects as a role that does not own the tables and cannot bypass the policies, and sets the tenant with `SET LOCAL` inside each transaction. Policies carry both `USING` and `WITH CHECK`. Tests run as that same role, never as a superuser.
- **Identifiers and values.** UUIDs, timestamps in UTC, money in integer paise, phone numbers in E.164.
- **Writes.** `Idempotency-Key` on every request with a side effect; `expected_revision` on updates to mutable records; the error shape from contracts.md.
- **Lists.** Cursor pagination, explicit filters, a stable default order. No endpoint returns everything; the timeline is one endpoint with one cursor across calls, chats and events.
- **Changes are echoed.** A write returns the full updated record, and the same record is pushed on the live stream to every session, the caller's included, so screens never refetch or guess.
- **Simulated data is marked.** Test and simulated messages and calls carry a flag and are left out of messaging windows, counters and reports. Outside production, messages go only to numbers on an allowlist.
- **Settings are data.** Switches such as approval mode and pause live in the database with who changed them and why, not in environment flags or process memory.
- **Who did it.** Every change records an actor: a user, the AI (with conversation and turn, or agent run), or an automation rule.
- **History cannot be rewritten.** Append-only tables are enforced by the database: the application role cannot update or delete them.
- **Fail closed.** A process refuses to start when a secret it needs is missing. No check is skipped because a token is unset, and nothing falls back to an unencrypted connection.
- **A WhatsApp customer is not always a phone number.** Meta is letting users hide their number, and every message webhook carries a business-scoped user id (BSUID). A contact can be reached by that id alone; when a number later turns up that may belong to the same person, a person reviews the merge.

## Database schema

Key columns only. Every table also has `id`, `tenant_id` (except `users`), timestamps, and `revision` where it is edited. Every column, with its type and what it is for, is in [crm-schema.md](crm-schema.md).

**Identity**

| Table | Key columns |
|---|---|
| `tenants` | name, timezone, settings |
| `users` | email, name, password hash |
| `memberships` | user, roles (admin, manager, salesperson, content editor, approver), status |
| `sessions`, `api_tokens` | token hash, scopes, expiry |
| `user_tokens` | one-time links for an invitation or a password reset: purpose, token hash, expiry, used time |
| `notifications`, `push_devices` | what a user should be told, and read state; the phones to push it to |
| `audit_events` | actor type and id, action, entity, before and after, request id; append-only |

**Catalog**

| Table | Key columns |
|---|---|
| `projects` | name, city, status, current published version |
| `project_versions` | version, status (draft to revoked), the facts document in today's `project.yaml` shape, approver, published time, results of its checks and test questions |
| `reconfirmations` | a person confirming that a published version's prices still hold: which part, who, when. Freshness reads this, so the version itself is never edited |
| `playbook_versions` | version, status, the call-script document in today's `tenant.yaml` shape |
| `materials`, `material_versions` | kind, title, approval, file, WhatsApp media id and its expiry |
| `files` | storage key, content type, size, checksum |

**CRM**

| Table | Key columns |
|---|---|
| `contacts` | display name, language, city |
| `contact_points` | kind (phone, WhatsApp, email), value, primary flag; unique per tenant |
| `consents` | channel, purpose, granted or withdrawn, evidence (enquiry, or conversation and turn), wording |
| `suppressions` | scope (all, voice, WhatsApp), reason, evidence, effective and lifted times |
| `enquiries` | contact, project, source, campaign, ad source, raw payload, received time; never edited |
| `ad_sources` | provider ad id, kind, text, media file, project (empty until someone assigns it), archived time |
| `imports` | one file import: the file, the column mapping, totals, and the result for every row |
| `tags`, `taggings` | free labels on contacts, opportunities and conversations |
| `contact_stats` | messages and calls in and out, last inbound and outbound time, contacts made today |
| `thread_reads` | user, contact, read up to |
| `pipelines`, `pipeline_stages` | stage name, position, fixed category (new, contacted, interested, appointment, visited, negotiation, won, lost) |
| `opportunities` | contact, project (may be empty until it is known), stage, status (open, paused, won, lost), owner, lost reason, paused until, next action time, first contacted time, closed time, booking reference and unit |
| `lost_reasons` | the reasons offered when a lead is marked lost; the workspace's own list |
| `stage_changes` | from, to, actor, reason, evidence |
| `observations` | field, typed value, original phrase, source (customer confirmed, salesperson, AI inferred), conversation and turn |
| `tasks` | type, opportunity, assignee, due time, status, origin (user, AI, automation) |
| `appointments` | type (site visit), status (requested to completed or no-show), preferred day and window, scheduled time, assignee |
| `notes` | body, author, whether the agent may see it |

**Conversations and chat**

| Table | Key columns |
|---|---|
| `conversations` | contact, opportunity, channel, direction, purpose, status, owner (bot or human) and ownership epoch, outcome, pinned project and playbook versions, start and end |
| `turns` | sequence, speaker, text, times, complete or interrupted, scripted or model-written |
| `conversation_events` | sequence, kind, payload: the engine events now written to `.calls/` |
| `summaries` | conversation, structured body, model and prompt version |
| `messages` | thread, direction, kind, body or template and parameters, material version, provider message id, client message id, status, error code, sender, simulated flag, what the classifier made of it and how sure it was |
| `message_status_events` | message, status, provider time |
| `webhook_events` | provider, signature result, dedupe key, raw payload, processed time |
| `channel_accounts`, `whatsapp_templates` | provider (Meta directly, or a reseller), phone number id, encrypted credentials; template name, category, approval status |

**Actions and jobs**

| Table | Key columns |
|---|---|
| `action_requests` | type, arguments, idempotency key, status (requested to succeeded, failed or unknown), requester, conversation and turns, the checks applied and their result, and why it was allowed to run (approved by a person, allowed by policy, a person's command) |
| `jobs` (also the outbox) | topic, payload, available time, lease, attempts, last error |
| `idempotency_keys` | a write's key, who sent it, a hash of the request, and the response to replay if it is sent again |
| `events` | the one append-only history per contact: actor kind (customer, salesperson, AI, system, transport), type, payload, source reference. The timeline, replay and the live stream are read from it, and evidence points at its ids |
| `followup_rules` | trigger, conditions, effect, delay |

**Agent layer**

| Table | Key columns |
|---|---|
| `agent_runs` | agent, trigger, subject, status, model, prompt version, tokens in, out and cached, cost |
| `agent_steps` | run, sequence, model call or tool call, input, output, duration |
| `suggestions` | kind, target, whose inbox it belongs in, proposed action and arguments, reason, evidence (events), the other actions considered and the ones blocked with reasons, status (pending, approved, edited, rejected, superseded, expired, applied automatically), who decided |
| `interventions` | what the person did instead of the AI's proposal, a quick reason label, severity, the events affected, the suggestion or decision it corrected |
| `ai_dispatch` | per contact or opportunity: allowed, held (until a time, until the customer replies, until lifted) or taken back, with reason and who set it |
| `autonomy_policies` | action type, mode (suggest, apply with undo, apply), conditions |
| `ai_switches` | the two workspace switches: approve everything (on by default) and pause all AI activity (with a reason) |
| `copilot_threads`, `copilot_messages` | user, messages with tool calls |
| `briefs` | written summaries that are kept and refreshed: the brief for a lead, and a salesperson's plan for the day |

## REST API

The main endpoints, all under `/v1` unless shown otherwise. This table is the summary; who may call each route, what it takes and returns, the live-stream events and the error codes are in [crm-api.md](crm-api.md).

| Area | Endpoints |
|---|---|
| Sign-in and users | `POST /auth/login`, `POST /auth/logout`, `GET /me`, `GET/POST /users`, `PATCH /users/{id}`, `POST /auth/invitations/accept`, `POST /auth/password-reset/request` and `.../confirm`, `GET /me/badges` (the counts beside each menu item), `GET /me/plan` and `POST /me/plan/refresh` (the daily plan), `GET /notifications`, `POST /notifications/{id}/read`, `POST /push-devices` |
| Projects | `GET/POST /projects`, `GET /projects/{id}`, `POST /projects/{id}/versions` (import), `GET /project-versions/{id}`, `POST /project-versions/{id}/validate`, `.../publish`, `POST /project-versions/{id}/reconfirm` (prices still hold), and the same set under `/playbook-versions` for call scripts |
| Materials | `GET/POST /materials`, `POST /materials/{id}/versions` (upload), `.../approve`, `GET /materials?sendable=true`, `POST /files`, `GET /files/{id}/url` |
| Contacts | `GET/POST /contacts` (search, create with duplicate check), `GET/PATCH /contacts/{id}`, `GET /contacts/{id}/timeline`, `.../profile`, `POST/DELETE /contacts/{id}/suppression`, `POST /contacts/{id}/observations` (add or correct what is known), `GET/POST /contacts/{id}/consents`, `POST /contacts/{id}/merge`, `GET/POST /notes`, `PATCH /notes/{id}` |
| Enquiries | `POST /enquiries`, `POST /enquiries/import` (file plus column mapping; returns created, updated, skipped or failed for each row), `GET /enquiries`, `GET /ad-sources`, `PATCH /ad-sources/{id}` (assign a project), `GET /imports`, `GET /imports/{id}` |
| Tags and read state | `GET/POST /tags`, `POST /taggings/bulk`, `POST /contacts/{id}/read` |
| Pipeline | `GET /pipelines`, `PUT /pipelines/{id}/stages`, `GET/POST /opportunities`, `GET /opportunities/counts` (per stage, for the board), `GET/PATCH /opportunities/{id}`, `POST /opportunities/{id}/stage`, `GET /opportunities/{id}/call-options` (which call types may start now and, if none, why), `GET/PUT /lost-reasons` |
| Tasks and visits | `GET/POST /tasks`, `PATCH /tasks/{id}`, `GET/POST /appointments`, `POST /appointments/{id}/confirm`, `.../complete`, `.../cancel` |
| Calls | `POST /opportunities/{id}/calls` (start an AI call), `GET /conversations`, `GET /conversations/{id}`, `GET /conversations/{id}/stream` (live), later `.../takeover` and `.../release`, `GET /calls/due`, `POST /conversations` (log a call a person made themselves), `PATCH /conversations/{id}` (correct the outcome), `POST /conversations/{id}/end` |
| Chat | `GET /contacts/{id}/messages`, `POST /contacts/{id}/messages`, `GET /inbox/threads`, `POST /messages/{id}/retry`, `GET/POST /channel-accounts`, `GET /whatsapp/templates`, `PATCH /whatsapp/templates/{id}`, `POST /whatsapp/templates/sync` |
| Actions | `POST /actions`, `GET /actions`, `GET /actions/{id}`, `POST /actions/{id}/cancel` |
| Agent layer | `GET /suggestions`, `POST /suggestions/{id}/approve`, `.../edit`, `.../reject` (with a reason label), `POST /copilot/threads`, `GET /copilot/threads/{id}`, `POST /copilot/threads/{id}/messages` (streamed), `GET /agent-runs/{id}`, `GET/PUT /autonomy-policies`, `GET/PUT /ai/switches` (approve everything, pause), `PUT /opportunities/{id}/ai-dispatch`, `GET /contacts/{id}/replay` (everything needed to review one contact's history in one response), `GET/POST/PATCH /followup-rules` |
| Live updates | `GET /stream`: server-sent events for the signed-in user |
| Search, reports and settings | `GET /search` (people, leads and calls in one box), `GET /reports/funnel`, `GET /reports/activity`, `GET /reports/ai`, `GET/PATCH /tenants/current` (limits per customer, working hours), `GET /audit-events` |
| Voice worker | `GET /internal/v1/conversations/{id}/context`, `POST .../events`, `POST .../actions`, `POST .../end`, `POST /internal/v1/worker/heartbeat` |
| Webhooks | `GET/POST /webhooks/whatsapp` |

## How the voice agent connects

1. A salesperson starts a call from an opportunity. The backend checks that the contact is not suppressed, the project has a published version and the opportunity is open; creates the conversation; pins the versions; and dispatches the worker with a token for that one conversation.
2. The worker fetches the compiled call from the backend: instructions, openings, fixed lines, ending lines, pronunciations, and the details of this lead (enquiry source, materials sent and whether they arrived, the last summary, open promises, confirmed preferences). Compilation moves into the backend, using `policy_plane` as it is, so the worker no longer reads project files.
3. During the call the worker posts turns and events in small numbered batches. The backend stores them and pushes them to anyone watching.
4. When a line that promises something is spoken, the worker posts an action request with an idempotency key. The backend decides and queues it; the call does not wait.
5. At the end the worker posts the outcome. The backend closes the conversation and emits `conversation.ended`, which starts the post-call work below.

Before a call is dispatched, and again just before it is placed, the backend checks the workspace's calling hours and holidays, its daily call limit, the kill switch, and whether AI activity is paused. When several workspaces share the voice machines, calls waiting to be placed are taken from the workspaces in turn, so a workspace with a long queue cannot crowd out the others.

Two rules protect call quality. No backend request sits on the audio path: all are asynchronous with short timeouts. If the backend cannot be reached, the worker keeps the call going, buffers events to its local record as it does today, and replays them afterwards.

## The agent layer

### What the research says

- **Start with fixed workflows; use open-ended agents only where the path cannot be known in advance.** Anthropic's guidance separates workflows (model calls arranged by code) from agents (a model choosing its own tool calls in a loop) and recommends the simplest design that works.
- **Background agents with a review queue suit this work better than a chat box.** The "ambient agent" pattern has agents react to events and bring a person in to approve, edit, reject or answer a question. The queue needs stored state so a decision made hours later resumes correctly.
- **In AI-first CRMs, automatic capture is the proven feature.** Records updating themselves after a call or meeting is what the current products do best; "next best action" is the least documented and has no independent accuracy testing that this search found. This backend owns the calls, so capture comes almost free.
- **In sales, people plus agents outperform agents alone.** Reports on autonomous outreach are consistent about its failures, and the common practice is human review of any reply that touches price, negotiation or a competitor. The figures behind this are vendor-reported.
- **Tools must be designed for the agent.** A few task-shaped tools with clear names and concise results beat a wrapper around every endpoint. Large, overlapping tool sets are a known cause of failure.
- **Limit what an injected instruction could do.** An agent that reads untrusted text (caller speech, WhatsApp messages), can see private data, and can change state or message the outside world should not act alone ("Rule of Two"). Design for the case where an injection gets through.
- **Evaluate from the first day.** Grade what was produced, not the path taken; read transcripts to check the graders; keep a regression set built from real failures.
- **Expose the CRM to agents through MCP.** HubSpot and Attio ship hosted MCP servers that act with each user's own permissions; Attio's allows reads freely and asks for confirmation on writes.

Most of the CRM and sales sources are vendor-written; they are listed at the end with that caveat.

### What the salesperson gets

| Feature | Starts when | Kind | Default |
|---|---|---|---|
| Post-call record: summary, extracted preferences and objections with the transcript lines that support them, a check that the recorded outcome matches what was said | A conversation ends | Workflow | Applied automatically, marked as AI-inferred |
| Suggestions inbox: stage change, task, visit request, follow-up call, each with its evidence and a one-click approve, edit or reject | The post-call workflow or a monitor proposes something | Queue | Waits for a person |
| Opportunity brief: who they are, what they want, objections, open promises, last contact, next step. The same brief prepares the voice agent's next call | Any change to the opportunity | Workflow | Automatic |
| WhatsApp reply drafts, grounded in the published project facts and the thread | A customer message arrives | Workflow | A person sends it |
| Opt-out detection in chat | A customer message arrives | Workflow | Suppression applied at once, without waiting for a person |
| Daily plan: overdue tasks, promises nobody has kept, opportunities gone quiet, brochures that did not arrive | Each morning, and on events | Monitor | Shown, with proposed actions |
| Copilot: "what did Rahul say about price?", "who should I call first?", "book Meena for Sunday at 11" | The salesperson asks | Agent with tools | Reads run freely; writes show a confirmation |
| Later: call review against the script for managers, duplicate and missing-data clean-up, questions answered from fixed metrics | | | |

### How it is built

- **Agents propose; the platform acts.** An agent never writes to CRM tables or sends a message. It produces a typed proposal, which becomes a suggestion or, where the policy allows, an action request. Action requests go through the same checks and ledger as a salesperson's button and the voice agent's promises. This one rule gives approval, audit, undo and the injection limit together.
- **An autonomy setting per action type.** Suggest only; apply with undo (internal and reversible, such as adding an inferred preference or a task); apply (the summary). Messages to customers always need a person, except a pre-approved template sent because the customer agreed to it on a call. The setting moves up only when the acceptance rate for that kind of suggestion earns it.
- **Three states, kept apart.** Who controls the live interaction (the AI or a person), whether the AI may work on this contact at all, and which class of action is allowed. One combined state could not express "a person owns this call" and "send the AI no more work for this customer" at once. Taking work back needs a reason and can last until a time, until the customer replies, or until lifted.
- **Two workspace switches.** Approve everything, on by default, which overrides the per-action setting; and pause all AI activity, which needs a reason and lets an exchange in progress finish.
- **The decision is recorded before the action.** Each proposal stores the state it saw, the actions it considered, the ones blocked and why, and the one chosen, before anything is sent, so a takeover never erases what the AI was about to do.
- **Corrections are captured without typing.** An edit, a rejection, a denied call, a takeover or taking work back is stored as an intervention beside the AI's proposal, with a one-tap reason: safety, wrong context, tone, policy, timing, repetitive, customer fatigue, preference. These are the raw material for the evaluation set, and the loop is supervised work, captured corrections, replay, change, redeploy.
- **Customer fatigue is checked, not assumed.** Contacts made today, call attempts, unanswered calls and repeated proposals are counted per contact. Past a limit the AI is held automatically, and a salesperson can set "not today" or "approve the next few".
- **The AI steps back when a person steps in.** A manual reply or takeover claims the thread until the person releases it, and a lead a person has classified is no longer the AI's to chase.
- **Late schedules are reviewed, not run.** A follow-up that is long overdue, or failed when it woke, goes to the inbox instead of executing.
- **"Unsure" is an answer, and it blocks autonomous action.** Incoming messages are classified by fixed rules where they suffice (an opt-out keyword), otherwise by a model with a confidence floor. If the model is unavailable, fails or is under the floor, the result is "indeterminate", nothing runs on its own, and a person decides. A call may end with that outcome too.
- **Suggestions go stale.** A new customer message or call supersedes pending suggestions built on the old context.
- **Tools, few and task-shaped.** Reading: `search_contacts`, `get_opportunity_brief`, `get_conversation`, `search_conversations`, `list_my_tasks`, `get_pipeline_snapshot`, `get_project_facts`, `get_message_thread`. Proposing: `propose_stage_change`, `propose_task`, `propose_appointment`, `draft_message`, `propose_observation`, `request_send_material`. The tenant and the user come from the server's context, never from the model's arguments. One registry serves the copilot now and the MCP server later.
- **Changes run in shadow first.** A new prompt or model version for an agent runs beside the live one for the same triggers. Its output is stored and compared, never acted on, and an error in it changes nothing. It goes live only when its shadow record against what people approved is good enough.
- **Every fallback has a reason.** When a model's turn is rejected (no JSON, invalid JSON, schema failure, a disallowed action, too long, a timeout) and a safe line is used instead, the reason is recorded on the turn or run, so fallbacks can be counted and reviewed.
- **Every run is recorded.** `agent_runs` and `agent_steps` hold what was read, what was proposed, the model, the prompt version, tokens and cost, so a bad suggestion can be traced and replayed.
- **Untrusted text is data.** Transcripts and customer messages are passed as quoted material, and no tool accepts a free-form recipient or address.
- **Models.** The provider sits behind one small interface. The default proposed here is Claude through the official SDK: `claude-opus-5-5` for the copilot and post-call reasoning, with `claude-sonnet-5-5` or `claude-haiku-5-5` as lower-cost options for high-volume extraction if evaluation shows they hold up. Structured outputs give schema-valid extraction; the SDK's tool runner drives the copilot loop with a gate before each write; prompt caching covers the fixed instructions and tool list; the batch interface halves the cost of work that can wait, such as overnight re-checks. The voice reply model is separate and stays as it is.
- **Evaluation.** A set of real test calls with the summary, extractions and suggestions a careful person would produce; code checks for exact values and evidence links; a model grader for summary quality, checked against human judgment; run on demand because each run costs money. Each case is cut at a point in time, and a decision is judged only on what was known then. Besides exact values, the runner reports sales behaviour: chasing too hard or too little, repeating an action, looping, closing too early, missing a handoff. Each assertion is a hard failure or a warning, and one command compares two runs. No agent's autonomy is raised without it.

## Screen check

Eleven screens were drawn in Figma from this plan and the schema, to find what a working day in the product needs that the backend did not yet provide: [Sales CRM, screens for backend check](https://www.figma.com/design/68vOfE8Kml756ttdwW56XT). Under each screen is a note listing the endpoints and tables it uses and the gaps it exposed. The screens are a checking tool at desktop size, not the final design; sign-in, phone layouts, taking over a live call by voice, recordings and the call-script editor were not drawn. Images of the screens are kept in [docs/design/crm-screens](../design/crm-screens/README.md), and each screen is described in [crm-ui.md](crm-ui.md).

Screens: Pipeline, Lead detail, WhatsApp inbox, AI inbox, Live call, My day (with the assistant), Enquiries and ad sources, Projects and materials, Settings for AI controls, Settings for team and channels, Reports.

What they showed was missing, and what was added above and in [crm-schema.md](crm-schema.md):

| Screen | Missing | Added |
|---|---|---|
| Every screen | The counts beside each menu item; one search box across people, leads and calls | `GET /me/badges`, `GET /search` |
| Pipeline, Inbox | A number that writes in before its project is known cannot be an opportunity, so it has no owner and no place on the board | An opportunity may start without a project; the project is set when the ad is mapped or the person says |
| Pipeline | One "AI state" label per card | Worked out by the server and returned with each opportunity; not stored |
| Lead detail, My day | Nowhere to keep the lead brief or the daily plan | `briefs` |
| Lead detail | No way to add or correct a preference, to keep notes, or to see and record consent | `POST /contacts/{id}/observations`, `/notes`, `/contacts/{id}/consents` |
| Lead detail | "Start AI call" cannot tell which call types are allowed now, or why none is | `GET /opportunities/{id}/call-options` |
| Lead detail | Marking a lead booked needs a booking reference and unit | Columns on `opportunities`, with `closed_at` |
| Inbox | What the classifier decided about a message is not readable | Classification and confidence on `messages` |
| Inbox | The composer needs the approved templates and the materials that may be sent | `GET /whatsapp/templates`, `GET /materials?sendable=true` |
| AI inbox | A suggestion has no owner, so "my inbox" cannot be filtered | `suggestions.assignee_user_id`, defaulting to the lead's owner |
| AI inbox | An overdue follow-up offers run now, reschedule and drop | No new endpoint: these are approve, edit and reject on that suggestion |
| Live call | A person cannot end a call from the screen, correct its outcome afterwards, or log a call made from their own phone | `POST /conversations/{id}/end`, `PATCH /conversations/{id}`, `POST /conversations`; a `manual_phone` channel; a `correct_outcome` intervention |
| My day | "AI calls due" is a list nothing returned | `GET /calls/due`, from follow-up rules and approved suggestions |
| My day | Telling someone a task is overdue | `notifications`, `push_devices` and their endpoints |
| Enquiries | An import kept no record, so its row results vanished after the response | `imports` |
| Enquiries | An enquiry from someone on the do-not-contact list | A rule, not a table: it is shown as blocked and never lifts the block |
| Projects | Reconfirming prices would have meant editing a published version | `reconfirmations`, read by the freshness check |
| Projects | Check and test results of a version were not kept; call scripts had no endpoints; no general upload | `project_versions.check_results`, `/playbook-versions`, `POST /files` |
| Settings | Follow-up rules, limits per customer and working hours could not be changed; no view of who changed what | `/followup-rules`, `PATCH /tenants/current`, `GET /audit-events` |
| Settings | Inviting a person and resetting a password need one-time links; the WhatsApp number and templates had no endpoints; lost reasons were free text | `user_tokens` and the auth endpoints, `/channel-accounts`, `/whatsapp/templates`, `lost_reasons` |
| Reports | No report endpoints; "first call within 10 minutes" had nothing to measure from | `/reports/funnel`, `/reports/activity`, `/reports/ai`; `opportunities.first_contacted_at` |

## Lessons from the earlier backend

Taken from a read-only review of `whatsapp-bot/backend` in the earlier sales-agent project on 2026-10-12: its design notes under `specs/`, `server-requirements.md` and `server-todo.md`, and the outline of its approval, automation and WhatsApp modules. No code, data or credentials were copied, and nothing here depends on that repository.

Adopted:

| Lesson | Where it came from | Where it lands here |
|---|---|---|
| One append-only event history is the truth; timelines and replay are derived from it and can be rebuilt, and notes anchor to event ids | `specs/backend/supervised_conversation_v1.md` | The `events` table and `GET /contacts/{id}/replay` |
| Record the agent's decision, with the options it rejected, before it acts | Same note, "agent policy snapshot" | Decision fields on `suggestions` |
| Capture every human correction automatically, with what the agent would have done, and label it in one tap | Same note, "intervention envelope"; `specs/agent1/ui-discussion.md` | `interventions`; the evaluation loop |
| Ownership, dispatch and supervision level are three different states | `ui-discussion.md`, "Ownership vs dispatch state" | `ai_dispatch`, kept apart from conversation ownership and autonomy |
| An approve-everything switch that starts on, and a pause switch with a reason that stops gracefully | `specs/agent1/sw-chat-ui-design.md` | Workspace switches |
| Show whether an action ran because a person approved it or because policy allowed it | Same note; the execution rules in `helpers/supervised-execution.js` | "Why it was allowed" on `action_requests` |
| Customer fatigue is a first-class concern with its own signals and holds | `ui-discussion.md`, "User fatigue" | Contact counters and automatic holds |
| A follow-up that is long overdue is flagged for review instead of run | The wake loop in `helpers/agent-automation.js` | The overdue guard |
| The agent stays out from the moment a person claims or takes over a thread until it is released, and never chases a lead a person has tagged | Same module; `specs/policy_v1_decisions.md`, decision 4 | Step-back rules |
| A classifier that is switched off, fails or is under its confidence floor returns "unavailable", and that blocks autonomous action; a call outcome may be "indeterminate" | Same module; decision 3 | Message classification and call outcomes |
| Leads arrive as WhatsApp messages from ads; map the ad to its owner, and list unmapped ads for a person | `specs/backend/domain_model_v2.md` | `ad_sources` and enquiries from ad clicks |
| Store the raw webhook, acknowledge, then process; keep a replay for what was not processed; a failure in an extra step must not lose the message | `routes/transports/whatsapp/index.js`; `domain_model_v2.md` | Webhook intake and its replay command |
| Simulated messages are marked and left out of the messaging window; test contacts are on an explicit list before anything destructive touches them | The messaging-window query; `sql/migrations/20260831_test_contact_phone_allowlist.sql` | "Simulated data is marked". Using the list to limit sends outside production is an extension made here |
| Paginate from the start, one timeline with one cursor, filters on the server, counters computed on the server, writes that return the record and push it to every session, server-confirmed read state, imports and bulk tagging done on the server with per-row results | `server-requirements.md`, `server-todo.md`: all found after the screens were built | Conventions, and the tags, read-state and import endpoints |
| The agent signs in with its own short-lived credentials, separate from people | `policy_v1_decisions.md`, decision 8 | The conversation token for the worker |
| Keep the WhatsApp provider behind an adapter and convert payloads to one shape at the edge | The Meta and reseller paths in `routes/transports/whatsapp/` | `channel_accounts.provider` |
| AI policy changes rolled out as disabled, shadow or enabled, falling back to the current choice on error | `sw-agent` replay planner, through the 2026-10-18 notes in `Reverse Engineering/` | Shadow runs in the agent layer |
| Evaluation metrics for sales behaviour and assertions graded by severity, on cases cut at a point in time | `sw-agent` corpus evaluator and replay invariants | The evaluation bullet above |
| A reason code for every fallback from a model's turn | `sw-agent` turn response schema | `turns.fallback_reason` |
| Immutability enforced in the database, and DB tests that check they are on the test database first | `whatsapp-bot` voice evidence triggers and DB tests | Conventions; build plan tasks 1.2 and 1.3 |
| Calling hours, holidays, kill switches, a pause check before dialling, daily caps and fair dispatch | `sw-agent` call scheduler | How the voice agent connects |
| Contacts identified by Meta's business-scoped user id, with a merge review | `whatsapp-bot` BSUID identity reviews | Conventions; `contact_points` |
| Read-only investigation commands, and launchd jobs with a profile safety check | `sw-agent` `devctl` and `launchd/` | Build plan tasks 3.7 and 7 |
| Two known defects worth not repeating: template button positions must use the button's original place, and the registration PIN must be stored encrypted | `known-issues.md` | Notes for the WhatsApp adapter |

Deliberately not followed:

| Earlier choice | Why not here |
|---|---|
| Business logic in database functions, on a generic folder, detail and link-table schema | Hard to test and to change; logic stays in Python on plain tables |
| A schema per tenant, queried across with generated unions | That project later collapsed to one tenant in one schema; here it is one schema with `tenant_id` and row-level security |
| One `apply-txn` endpoint dispatching every operation | Resource endpoints suit generated clients and per-route permissions; the useful part, echoing every change to all sessions, is kept |
| Much behaviour set by environment flags, with runtime overrides held in memory | Hard to audit and partly lost on restart; settings are rows |
| Opt-in as one flag that any later message turns back on, and a send path that did not check it | Consent and suppression are separate records checked before every send |
| Matching phone numbers by their last ten digits | E.164 values with a unique index |
| Logging full webhook bodies and headers; endpoints left without authentication | Logs carry ids, not content; every route authenticates |
| Approval, rendering, sending and thread state in one very large module | One module per concern, as in the layout above |

## The first journey

The phases below are ordered to make this one journey work end to end before anything is widened. It is also the acceptance script.

1. An enquiry for a test contact on Grandstand, with its source, creates a contact and an opportunity in New, assigned to a salesperson.
2. The salesperson starts the Introduction call from the opportunity; a tester answers in the browser. The agent can say where the enquiry came from.
3. The customer asks the price, answered from the published price list, accepts the brochure and confirms their WhatsApp number.
4. The call ends; the opportunity moves to Contacted; the transcript and outcome are on the timeline.
5. The brochure template is sent, and the timeline shows sent, delivered and read. If it fails, the owner gets a task.
6. The post-call record appears: summary, preferences, and a suggested follow-up call.
7. In the follow-up call the agent knows the brochure arrived and what was asked before. The customer objects to the price and asks for Sunday morning; an appointment request and a "confirm visit time" task are created.
8. The salesperson confirms a time; the stage moves to Visit scheduled and a confirmation template goes out.
9. The salesperson marks the visit completed; the stage moves to Visited.
10. Throughout: an opt-out at any point blocks later sends and calls, and a failed delivery changes how the next call opens.

A second way into the same journey: the customer taps a Click-to-WhatsApp ad and writes first. The ad identifies the project, the enquiry is created from that message, and replies need no template while the messaging window is open. An ad nobody has mapped to a project is listed for someone to assign, and the contact's enquiry is completed once it is.

## Development phases

| Phase | Builds | Done when |
|---|---|---|
| 0. Decisions and contract | Answers to the open decisions; schema and endpoint list frozen for the first journey; the journey written as API-level tests | The tests exist and fail for the right reasons |
| 1. Foundation | Package skeleton, migrations, tenancy with row-level security, sign-in and roles, invitations and password reset, audit, conventions for errors, idempotency and pagination, files, the job worker, domain events, the live stream | Two seeded workspaces; a test proves neither can read the other's rows through any route |
| 2. CRM core | Contacts with duplicate check, enquiries (manual, and file import with column mapping and per-row results), project import and publish, pipeline, opportunities, tasks, appointments, notes, tags, the single timeline, search across people, leads and calls, contact counters, menu counts, imports that keep their row results, price reconfirmation | An enquiry becomes a contact and an opportunity that can be moved, assigned and searched through the API |
| 3. Voice integration | Start-call endpoint, call compilation in the backend with lead details, worker switched to the internal API, turns and events stored, live transcript, ending a call from the screen, correcting an outcome, logging a call a person made | A browser call started from an opportunity appears as a conversation with its transcript and outcome; a backend outage does not interrupt the call |
| 4. Actions and WhatsApp | Action registry, checks and ledger, the sender, templates and media, webhook intake and status with a replay command, incoming messages, enquiries from ad clicks, read state, the test-number allowlist, consent and suppression | The brochure promised on a call arrives on a test phone and the timeline shows sent, delivered and read; an opt-out blocks the send |
| 5. Agent layer, first version | Model client with run logging and cost, decision records, post-call workflow, suggestions inbox with interventions and reason labels, the approve-everything and pause switches, stored briefs for leads, evaluation set and runner | After a test call the summary, preferences and suggestions appear, and the evaluation set passes its bar |
| 6. Copilot, drafts and monitors | Tool registry, copilot with streamed replies, WhatsApp reply drafts and message classification, daily plan, follow-up rules with the overdue guard, kept-promise monitor, fatigue limits, AI dispatch and step-back rules, notifications and push, the three reports | A salesperson can run a working day from the inbox and the copilot in API tests |
| 7. Hardening and MCP | MCP server over the same tools, quotas, retention and deletion, backups, tracing, load test | The P01 to P20 scenarios that apply pass against the backend |

Phases 1 to 4 complete steps 1 to 5 and 8 to 10 of the first journey, and phase 5 adds steps 6 and 7, which completes it. Phase 5 is where the backend starts doing work for the salesperson. The tasks within each phase, what each must prove, and which tables each phase creates are in [crm-build-plan.md](crm-build-plan.md). Each phase ends with its tests, lint and README commands verified.

## Testing

- Tests run against real PostgreSQL, because row-level security and locking do not exist in a substitute, and as the application role.
- The worker's internal API has contract tests using the existing fake engine, so the voice plane and the backend cannot drift apart unnoticed.
- WhatsApp is tested through a fake provider and recorded webhook payloads, including duplicates and out-of-order status.
- Agent evaluations are separate from the unit tests and run on demand.

## Open decisions

| Decision | Proposed | Needed before |
|---|---|---|
| Hosted model for the agent layer: transcripts and chats leave the machine | Claude through its SDK, behind an interface, with the data terms agreed | Phase 5 |
| WhatsApp account for the prototype | One business account you control, test recipients only | Phase 4; verification and template approval take time, so start early |
| WhatsApp through Meta directly or through a reseller | Meta directly for the prototype; keep the provider behind one adapter, since the earlier backend had to support both and they differ in message ids, template calls and webhook setup | Phase 4 |
| Do enquiries arrive from Click-to-WhatsApp ads | Assume yes and build the ad-to-project mapping in phase 4 | Phase 4 |
| A minimal web screen during the backend build, or the API alone | API alone through phase 4, then the inbox and timeline screens | Phase 1 |
| Sign-in method | Email and password for the prototype | Phase 1 |
| Tenant and opportunity model | Developers; one contact and one project | Phase 0 |

On 2026-10-17 the sign-in method and the WhatsApp account (your own, through Meta directly) were decided, with the rest of the build plan's [Decisions](crm-build-plan.md#decisions) table, which is where decisions are recorded from now on.

## Sources

Agent design and practice:

- Anthropic, [Building effective agents](https://www.anthropic.com/research/building-effective-agents), [Writing effective tools for agents](https://www.anthropic.com/engineering/writing-tools-for-agents), [Effective context engineering for AI agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents), [Demystifying evals for AI agents](https://anthropic.com/engineering/demystifying-evals-for-ai-agents)
- Background agents and the review queue: [Sequoia, Ambient Agents and the New Agent Inbox](https://sequoiacap.com/podcast/training-data-harrison-chase-2), [AgentMail on the agent inbox](https://www.agentmail.to/insights/langchain-agent-inbox)
- Injection limits: [Simon Willison on the Agents Rule of Two](https://simonwillison.net/2025/Nov/2/new-prompt-injection-papers/)
- Durable execution: [DBOS, crash-proof agents](https://dbos.dev/blog/durable-execution-crashproof-ai-agents), [DBOS Transact for Python](https://github.com/DBOS-project/dbos-transact-py), [Particula comparison](https://particula.tech/blog/durable-execution-ai-agents-temporal-inngest-restate)
- PostgreSQL row-level security: [Bytebase, common footguns](https://www.bytebase.com/blog/postgres-row-level-security-footguns/), [StackHarbor, multi-tenant RLS](https://stackharbor.com/en/knowledge-base/pg-row-level-security-multi-tenant/)

CRM, sales and WhatsApp, mostly vendor-written and to be read with that in mind:

- AI in CRMs: [Octave comparison of Breeze, Agentforce and Einstein](https://www.octavehq.com/post/hubspot-breeze-vs-salesforce-agentforce-vs-einstein), [Coffee on Day.ai and Attio](https://coffee.ai/articles/day-ai-vs-attio-review)
- CRM MCP servers: [Truto on Attio's MCP server](https://truto.one/blog/best-mcp-server-for-attio-in-2026/), [MintMCP on HubSpot's](https://www.mintmcp.com/docs/hubspot-mcp-setup), [MCP Bundles roundup](https://docs.mcpbundles.com/blog/best-mcp-servers-sales-crm)
- Autonomous outreach: [SaaStr, six months of AI SDRs](https://www.saastr.com/6-months-of-ai-sdrs-whats-worked), [Instantly, AI SDR limitations](https://instantly.ai/blog/ai-sdr-limitations-honest-assessment/)
- Indian real-estate CRMs: [Sell.do](https://www.sell.do/real-estate-crm), [Sell.do comparison with LeadSquared and Zoho](https://www.sell.do/blog/sell-do-vs-leadsquared-vs-zoho-real-estate-crm-india-2026)
- WhatsApp policy and pricing: [respond.io on the general-purpose chatbot ban](https://respond.io/blog/whatsapp-general-purpose-chatbots-ban), [Business Standard report](https://www.business-standard.com/technology/tech-news/meta-bans-ai-chatbots-from-whatsapp-business-api-chatgpt-to-shut-down-jan-2026-125102200335_1.html), [baat.ai on per-message pricing](https://baat.ai/blog/whatsapp-pricing-per-message). Third-party rate tables for India disagree with each other; Meta's own pricing page is the authority.
