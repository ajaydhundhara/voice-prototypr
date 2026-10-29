# CRM Backend: API

Status: proposed, 2026-10-13. Nothing is implemented. This is the route-level detail behind the REST API section of the [CRM backend plan](crm-backend.md): every route, who may call it, and what it does. Tables and columns are in [crm-schema.md](crm-schema.md); the screens that call these routes are in [crm-ui.md](crm-ui.md). The plan explains why; this file is the list to build and test against, and where it and the plan's summary table differ, this file is the one to follow.

Rules already set in [contracts.md](contracts.md) (idempotency, the error shape, ownership epochs, storing webhooks before acknowledging them) are used here and not argued again.

## Surfaces

| Surface | Caller | Authentication |
|---|---|---|
| `/v1/...` | The web app, for a signed-in user | Session cookie |
| `/internal/v1/...` | The voice worker | A short-lived token for one conversation; a service credential for the heartbeat |
| `/webhooks/...` | WhatsApp | The provider's signature |
| `/mcp` (later) | AI clients acting for a user | OAuth, with that user's permissions |

`GET /health`, outside these surfaces, reports whether the database is reachable (200 or 503).

The routes the browser speech harness uses today (`/voice/...`, `/internal/worker` and `/internal/sessions/{id}` in `src/voice_plane/api.py`) are not part of this API. They stay as they are until phase 3 moves the worker to `/internal/v1`.

## Conventions

### Requests and responses

- JSON in and out, field names in `snake_case`.
- Identifiers are UUID strings. Times are ISO 8601 in UTC, ending in `Z`. Money is an integer number of paise in a field ending `_paise`. Phone numbers are E.164.
- The workspace is never named in a path, a query or a body. It comes from the session, or from the worker's token.
- Every response carries `X-Request-Id`. A client may send its own; errors repeat it.
- A record from another workspace does not exist as far as the caller can tell: the answer is `404 NOT_FOUND`, never `403`.

### Sign-in and sessions

- `POST /v1/auth/login` sets a session cookie that is `HttpOnly`, `Secure` and `SameSite=Lax`. Only a hash of its value is stored.
- Every request that changes anything must carry an `Origin` header equal to the web app's origin, or it is refused with `403 FORBIDDEN`.
- A session acts in one workspace. A user who belongs to several names the workspace when signing in, and changes workspace by signing in again.
- Proposed lifetimes: a session ends after 12 hours without use and after 14 days at most. A password change ends the user's other sessions.

### Roles

A membership holds one or more roles. The tables below use these short names.

| Short name | Who it means |
|---|---|
| member | Any signed-in member of the workspace |
| owner | The owner of the lead concerned, or a manager or admin |
| manager | A manager or an admin |
| editor | A content editor or an admin |
| approver | A member with the approver role. Being an admin does not include it |
| admin | An admin |

Decided on 2026-10-17: every member can read every lead in the workspace, and only its owner or a manager can change it.

### Writes

- A request with a side effect carries an `Idempotency-Key` header. The same key with the same body returns the first response again; the same key with a different body is `409 IDEMPOTENCY_CONFLICT`. Keys are kept for at least 24 hours (proposed).
- An update to an edited record carries `expected_revision` in its body. If the record has moved on, the answer is `409 STALE_REVISION` with `current_revision`.
- A successful write returns the whole updated record. The same record is pushed on the live stream to every session in the workspace that may see it, the caller's included.

### Lists

- `?limit=` (default 50, at most 200) and `?cursor=`. The response is `{"items": [...], "next_cursor": "..."}`, with `next_cursor` null on the last page. Cursors are opaque.
- Filters are named query parameters. An unknown parameter is `422 VALIDATION_FAILED`, so a mistyped filter never returns everything.
- Each list has one fixed default order, given in its row below.

### Errors

The shape is the one in contracts.md: `{"code", "message", "retryable", "request_id", "current_revision"?}`. `message` is for a developer; the web app words its own text from `code`.

| Code | HTTP | Meaning |
|---|---|---|
| `UNAUTHENTICATED` | 401 | No session, or it has ended |
| `FORBIDDEN` | 403 | The role does not allow this, or the origin check failed |
| `NOT_FOUND` | 404 | No such record in this workspace |
| `VALIDATION_FAILED` | 422 | A field is missing or wrong; `details` lists each field |
| `STALE_REVISION` | 409 | The record changed since it was read |
| `IDEMPOTENCY_CONFLICT` | 409 | The key was used with a different body |
| `DUPLICATE_CONTACT` | 409 | The phone number already belongs to a contact; `details.contact_id` names it |
| `SUPPRESSED` | 409 | The contact is on the do-not-contact list for this channel |
| `CONSENT_REQUIRED` | 409 | No recorded permission for this channel and purpose |
| `WINDOW_CLOSED` | 409 | The WhatsApp messaging window is shut; only an approved template may be sent |
| `LIMIT_REACHED` | 409 | A per-customer limit for today has been reached |
| `AI_PAUSED` | 409 | AI activity is paused for the workspace, or held for this contact |
| `POLICY_BLOCKED` | 409 | A check refused the action; `details.check` names it |
| `SOURCE_EXPIRED` | 409 | The project has no published version, or the material is not approved |
| `OWNERSHIP_LOST` | 409 | The conversation's ownership epoch has moved on |
| `SUGGESTION_STALE` | 409 | The suggestion was superseded or has expired |
| `PROVIDER_UNKNOWN` | 502 | The provider did not say whether it accepted the request; it is being reconciled |
| `RATE_LIMITED` | 429 | Too many requests; `Retry-After` is set |

## Live updates

`GET /v1/stream` is a server-sent event stream for the signed-in user. The web app opens one and keeps it open; no screen polls.

- Each event has `id` (the id of the row in `events`, or a stream-only id), `event` (the type) and `data` (the full updated record, in the same shape the REST route returns).
- On reconnecting, the browser sends `Last-Event-ID` and the server replays what was missed. If that point is too old, the server sends `resync`, and the client reloads what is on screen.
- A user receives only what their role may read.

| Event | Sent when | Data |
|---|---|---|
| `opportunity.updated` | A lead is created, moved, reassigned, paused, or its AI state changes | The opportunity |
| `enquiry.received` | An enquiry arrives by any route | The enquiry with its result |
| `message.received`, `message.updated` | A WhatsApp message arrives; a message's status changes | The message |
| `thread.updated` | A thread's last message, unread count or window changes | The inbox row |
| `conversation.started`, `conversation.ended` | A call begins or ends | The conversation |
| `task.updated`, `appointment.updated` | Created or changed | The record |
| `suggestion.created`, `suggestion.updated` | Proposed; decided, superseded or expired | The suggestion |
| `action.updated` | An action request changes status | The action request |
| `brief.updated` | A lead brief or a day plan is rewritten or goes stale | The brief |
| `ai_switches.updated` | Approve-everything or pause is changed | The switches |
| `badges.changed` | Any count beside a menu item changes | The counts, as `GET /me/badges` returns them |
| `notification.created` | Something the user should be told | The notification |
| `resync` | The client is too far behind | Nothing |

`GET /v1/conversations/{id}/stream` is a second stream, open only while someone watches a live call. It carries `turn.completed` (one turn), `conversation.state` (listening, thinking or speaking), `observation.recorded`, `action.updated` and `conversation.ended`.

## Endpoints

All paths below are under `/v1`. "Who" uses the short names from [Roles](#roles).

### Sign-in and the signed-in user

| Method and path | Who | What it does |
|---|---|---|
| `POST /auth/login` | Anyone | Email, password and, for someone in several workspaces, `workspace` (its slug); without it they get `VALIDATION_FAILED` listing the choices. Sets the cookie; returns what `GET /me` returns |
| `POST /auth/logout` | member | Ends the session |
| `POST /auth/invitations/accept` | Holder of a one-time link | Sets the name and password, makes the membership active, signs in |
| `POST /auth/password-reset/request` | Anyone | Always answers `202`, whether or not the address is known |
| `POST /auth/password-reset/confirm` | Holder of a one-time link | Sets a new password and ends the user's other sessions |
| `GET /me` | member | The user, the workspace, the roles, and the settings the web app needs (timezone, limits per customer) |
| `GET /me/badges` | member | The counts beside the menu items: unread threads, suggestions waiting for me, tasks due or overdue, enquiries that need a person |
| `GET /me/plan` | member | Today's plan for this user, from `briefs`, with whether it has gone stale |
| `POST /me/plan/refresh` | member | Queues a rewrite of the plan; the new one arrives as `brief.updated` |
| `GET /notifications` | member | Newest first; filter `unread=true` |
| `POST /notifications/{id}/read` | member | Marks one read |
| `POST /push-devices` | member | Registers a phone or browser for push notifications |
| `POST /me/password` | member | Changes the member's own password, given the current one, and ends their other sessions |

### Team and workspace

| Method and path | Who | What it does |
|---|---|---|
| `GET /users` | member | Members with roles and state. Everyone needs the names, for owner pickers |
| `POST /users` | admin | Invites a person: email, name, roles. Creates the membership as `invited` and a one-time link, which is returned to the admin to pass on until the backend can send email |
| `PATCH /users/{id}` | admin | Changes roles, or removes a member from this workspace (status `removed`), which ends their sessions here. The last admin cannot be removed |
| `POST /users/{id}/password-reset` | admin | Creates a one-time password-reset link for the admin to pass on, until the backend can send email |
| `GET /tenants/current` | member | Name, timezone and settings |
| `PATCH /tenants/current` | admin | Limits per customer and working hours |
| `GET /audit-events` | manager | Newest first; filters for entity, actor, action and time |

### Projects, call scripts and materials

| Method and path | Who | What it does |
|---|---|---|
| `GET /projects` | member | Name, city, status, published version number, and the date after which prices stop being quoted |
| `POST /projects` | editor | Creates a project with no version yet |
| `GET /projects/{id}` | member | The project, the facts document of its published version, price freshness, and a short entry for every version |
| `POST /projects/{id}/versions` | editor | Imports a facts document, in the shape of today's `project.yaml`, as a new draft |
| `GET /project-versions/{id}` | member | One version in full, with its check results |
| `POST /project-versions/{id}/validate` | editor | Runs the checks and the generated test questions and stores the results on the version |
| `POST /project-versions/{id}/publish` | approver | Allowed only when the checks pass. The previous version becomes superseded in the same transaction |
| `POST /project-versions/{id}/reconfirm` | approver | Records that the prices, or one offer, still hold. The freshness period restarts; the version is not edited |
| `GET /playbook-versions`, `POST /playbook-versions` | member; editor | Lists call-script versions; imports a document in the shape of today's `tenant.yaml` as a draft |
| `GET /playbook-versions/{id}`, `POST .../validate`, `POST .../publish` | member; editor; approver | The same as for project versions |
| `GET /materials` | member | Filters for project and kind. `sendable=true` returns only approved materials that can go out on WhatsApp now |
| `POST /materials` | editor | Creates a material: kind, title, project |
| `POST /materials/{id}/versions` | editor | Attaches an uploaded file as a new version, waiting for approval |
| `POST /materials/{id}/approve` | approver | Approves the newest version and makes it the current one |
| `POST /files` | member | Uploads one file and returns its id. Type and size are limited by what it is for |
| `GET /files/{id}/url` | member | A link to download the file, valid for 5 minutes. The workspace, file and expiry are inside its signed token |
| `GET /files/{id}/content?token=` | Holder of a signed link | The file itself, as an attachment. An expired or altered link is `FORBIDDEN` |

Publishing is the only way facts reach a call. A call pins the versions that were published when it started.

### Contacts

| Method and path | Who | What it does |
|---|---|---|
| `GET /contacts` | member | Search by name or by the digits of a phone number; filters for tag, project and owner. Default order: most recent activity first |
| `POST /contacts` | member | Creates a contact with at least one phone number. A number already in use is `DUPLICATE_CONTACT` |
| `GET /contacts/{id}` | member | The contact and its contact points |
| `PATCH /contacts/{id}` | owner | Name, language, city, contact points |
| `GET /contacts/{id}/profile` | member | What is known: the current value of each observed field with its source, the enquiry, consents, suppression, AI dispatch, counters, and today's use of each limit |
| `GET /contacts/{id}/timeline` | member | One list with one cursor across calls, messages, stage changes, tasks, suggestions, notes and enquiries, newest first. `kind=` narrows it to calls, whatsapp, notes or changes |
| `POST /contacts/{id}/observations` | owner | Adds or corrects one field. The earlier value is kept and marked superseded; the source is `salesperson` |
| `GET /contacts/{id}/consents`, `POST /contacts/{id}/consents` | member; owner | Lists the consent records; records one, with its wording and evidence |
| `POST /contacts/{id}/suppression` | member | Do not contact: scope and reason. Takes effect at once and cancels queued sends and due calls for the contact |
| `DELETE /contacts/{id}/suppression` | manager | Lifts it. Requires the evidence that the customer asked to be contacted again |
| `POST /contacts/{id}/merge` | manager | Merges a duplicate into this contact; the history of both is kept |
| `POST /contacts/{id}/read` | member | Marks the thread read up to a given time, for this user |
| `GET /contacts/{id}/replay` | manager | Everything needed to review one contact's history in one response: events, decisions, interventions |
| `GET /notes`, `POST /notes` | member | Filter by contact, lead or conversation; adds a note. A note is hidden from the AI unless marked otherwise |
| `PATCH /notes/{id}` | The author, or a manager | Edits the note or changes whether the AI may see it |
| `GET /tags`, `POST /tags` | member; manager | Lists the workspace's labels; adds one |
| `POST /taggings/bulk` | member | Adds and removes tags on many contacts, leads or conversations; answers with a result for each |

### Enquiries and ad sources

| Method and path | Who | What it does |
|---|---|---|
| `GET /enquiries` | member | Newest first, each with its result: new lead, already a lead, ad not mapped, or do not contact |
| `POST /enquiries` | member | A manual enquiry: contact details, project, source, consent wording. Finds or creates the contact and opens a lead if there is no open one for that project |
| `POST /enquiries/import` | manager | A file id and a column mapping. Runs as a background job and returns the import record |
| `GET /imports`, `GET /imports/{id}` | manager | Past imports; one import with its totals and the result for every row |
| `GET /ad-sources` | member | Each advertisement with its project, how many people and messages came from it, and how many people are waiting for a project |
| `PATCH /ad-sources/{id}` | manager | Assigns a project, which completes the waiting enquiries and sets the project on their leads; or archives the ad |

An enquiry from someone on the do-not-contact list is stored and shown as blocked. It opens no lead and does not lift the block.

### Pipeline and leads

| Method and path | Who | What it does |
|---|---|---|
| `GET /pipelines` | member | Pipelines with their stages in order |
| `PUT /pipelines/{id}/stages` | admin | Replaces the list of stages: name, position, category. A stage that still holds open leads cannot be removed |
| `GET /lost-reasons`, `PUT /lost-reasons` | member; admin | The reasons offered when a lead is marked lost |
| `GET /opportunities` | member | Filters for project, owner, tag, stage, status and AI state. Returns the card fields shown in [Lead card](#lead-card). Default order: next action first, then most recent activity |
| `GET /opportunities/counts` | member | For the same filters: the number of open leads in each stage, and how many need the signed-in user |
| `POST /opportunities` | member | Opens a lead for an existing contact. The project may be left empty |
| `GET /opportunities/{id}` | member | The lead with its contact, stage, owner, tags, AI state, brief, next step and visit |
| `PATCH /opportunities/{id}` | owner | Owner, project, paused until, next action time |
| `POST /opportunities/{id}/stage` | owner | Moves it, with a reason. Moving to a lost stage needs one of the lost reasons; moving to a won stage needs a booking reference and unit |
| `GET /opportunities/{id}/call-options` | member | Which call types may start now, and for each that may not, why. See [Call options](#call-options) |
| `PUT /opportunities/{id}/ai-dispatch` | owner | Allows the AI on this lead, holds it (until a time, until the customer replies, or until lifted), or takes the work back. A hold or a take-back needs a reason and is recorded as an intervention |

### Tasks and visits

| Method and path | Who | What it does |
|---|---|---|
| `GET /tasks` | member | Filters for assignee (the caller by default), status, due before, and lead. Default order: due time, earliest first |
| `POST /tasks` | member | Creates a task for oneself or another member |
| `PATCH /tasks/{id}` | The assignee, or a manager | Completes it with a note, reassigns, changes the due time, or cancels |
| `GET /appointments` | member | Filters for assignee, lead, status and a date range. Earliest first |
| `POST /appointments` | owner | A visit request: the day and part of the day the customer prefers, or an exact time |
| `POST /appointments/{id}/confirm` | owner | Sets or changes the time. Moves the lead to the appointment stage and queues the confirmation template |
| `POST /appointments/{id}/complete` | owner | Records that the visit happened, which moves the lead to the visited stage, or that the customer did not come |
| `POST /appointments/{id}/cancel` | owner | Cancels with a reason |

Only a person confirms a visit time. The AI may create a request and never a confirmed appointment.

### Calls

| Method and path | Who | What it does |
|---|---|---|
| `POST /opportunities/{id}/calls` | owner | Starts an AI call of a given type. Runs the checks in [Call options](#call-options), creates the conversation, pins the published versions, dispatches the worker, and returns the conversation with the short-lived details the customer-side browser needs to join |
| `GET /calls/due` | member | AI calls that are due, from follow-up rules and approved suggestions; filter by owner |
| `GET /conversations` | member | Filters for status, contact, lead, outcome, owner and a date range. Newest first |
| `GET /conversations/{id}` | member | The call, its turns (paged), what was captured, the actions it asked for, the summary once written, and the pinned versions |
| `GET /conversations/{id}/stream` | member | The live stream for one call |
| `POST /conversations/{id}/end` | owner | Ends a live call from the screen by closing its media room. The worker then reports the end as usual |
| `PATCH /conversations/{id}` | owner | Corrects the outcome after the call. The AI's outcome is kept, and the change is recorded as a `correct_outcome` intervention |
| `POST /conversations` | member | Logs a call a person made from their own phone: channel `manual_phone`, time, length, outcome, note |
| `POST /conversations/{id}/takeover`, `.../release` | owner | Later: a person takes a live call over, and hands it back. Each raises the ownership epoch |

### Chat

| Method and path | Who | What it does |
|---|---|---|
| `GET /inbox/threads` | member | One row for each contact with messages: last message, unread count for this user, whether the messaging window is open and until when, and whether the last send failed. Filters `unread=true` and `mine=true`. Most recent message first |
| `GET /contacts/{id}/messages` | member | The thread, newest first |
| `POST /contacts/{id}/messages` | owner | Sends text, a template with its parameters, or a material. Must carry a `client_message_id`, so a retry from the browser is never a second message |
| `POST /messages/{id}/retry` | owner | Tries a failed message again |
| `GET /channel-accounts` | member | The workspace's WhatsApp number, provider and quality rating. Credentials are never returned |
| `POST /channel-accounts` | admin | Connects a WhatsApp number: provider, phone number id, business account id, display number, and the credentials, which are stored encrypted |
| `GET /whatsapp/templates` | member | Templates with their approval status and what each is used for |
| `POST /whatsapp/templates/sync` | admin | Fetches the current template list and statuses from the provider |
| `PATCH /whatsapp/templates/{id}` | admin | Sets what a template is used for, such as the brochure or a visit confirmation, so a send picks the right one |

Before a message is handed to the provider, these are checked in order: the do-not-contact list, consent for the purpose, the messaging window (free text needs an open window; otherwise only an approved template), the material's approval, and, outside production, the list of allowed test numbers. The do-not-contact check runs again immediately before submission. The per-customer limits hold the AI; for a person they are shown and, as proposed, not enforced.

### Actions

An action request is the one way anything with an outside effect happens, whoever asks: a salesperson's button, the voice agent's promise, an approved suggestion, or the assistant.

| Method and path | Who | What it does |
|---|---|---|
| `POST /actions` | member | Asks for an action: a type and its arguments. Recorded as allowed by a person's command, then checked and queued |
| `GET /actions` | member | Filters for contact, lead, conversation, type and status |
| `GET /actions/{id}` | member | One request with each check that ran, why it was allowed, its attempts and its result |
| `POST /actions/{id}/cancel` | The requester, or a manager | Allowed until it has been submitted to a provider |

Types: `send_material`, `send_message`, `request_visit`, `create_task`, `change_stage`, `record_observation`, `suppress_contact`, `schedule_followup`. Statuses run from `requested` through `awaiting_approval`, `authorized`, `queued` and `submitted` to `succeeded`, `failed`, `unknown`, `rejected` or `cancelled`. `unknown` means the provider did not confirm; it is reconciled and never retried blindly.

### Agent layer

| Method and path | Who | What it does |
|---|---|---|
| `GET /suggestions` | member | Filters for status, kind, contact and assignee (the caller by default; a manager may ask for everyone's). Oldest waiting first |
| `POST /suggestions/{id}/approve` | The assignee, or a manager | Turns the proposal into an action request and returns both |
| `POST /suggestions/{id}/edit` | The assignee, or a manager | Approves a changed version: the final action and a reason label. The change is stored as an intervention beside the original |
| `POST /suggestions/{id}/reject` | The assignee, or a manager | Needs a reason label; a note is optional. Stored as an intervention |
| `GET /agent-runs/{id}` | The assignee of a suggestion from it, or a manager | The run with its steps, model, prompt version, tokens and cost |
| `GET /ai/switches` | member | Approve-everything and pause, with who changed each and when |
| `PUT /ai/switches` | manager | Changes either switch. Pausing needs a reason and lets a call in progress finish |
| `GET /autonomy-policies`, `PUT /autonomy-policies` | member; admin | What the AI may do for each action type: suggest, apply with undo, or apply. Sending a customer any message other than an approved template promised on a call cannot be set above suggest |
| `GET /followup-rules`, `POST /followup-rules`, `PATCH /followup-rules/{id}` | member; manager | The rules that propose what happens next, each with how late it may run before it is reviewed instead |
| `POST /copilot/threads` | member | Starts a conversation with the assistant |
| `GET /copilot/threads/{id}` | The thread's user | The thread and its messages |
| `POST /copilot/threads/{id}/messages` | The thread's user | Sends a message. The answer is streamed: text, the tools it is using, and any action it proposes |

A suggestion is acted on once. Approving or editing one that has been superseded or has expired is `SUGGESTION_STALE`. A follow-up that became overdue is an ordinary suggestion marked `overdue`: running it now is approve, rescheduling it is edit with a new time, and dropping it is reject.

The assistant reads freely and never writes. When it wants to change something it returns the proposed action in its answer, and the web app shows it for confirmation. Confirming is `POST /actions` with that action, which the server checks again as it would any other.

### Search and reports

| Method and path | Who | What it does |
|---|---|---|
| `GET /search?q=` | member | People, leads and calls in one answer, grouped by kind. Names match loosely; phone numbers match on the digits typed |
| `GET /reports/funnel` | member | For a project and a period: enquiries received, and how many leads reached each stage category |
| `GET /reports/activity` | member | Share of new leads first contacted within a given number of minutes, materials delivered out of sent, visits completed out of scheduled |
| `GET /reports/ai` | member | For each kind of suggestion: proposed, accepted, edited or rejected, the reason labels given, and cost |

A salesperson's reports cover their own leads; a manager's cover the workspace. Simulated calls and messages are left out of every report.

## Shapes

Examples of the records the screens depend on most. Fields not shown follow the columns in [crm-schema.md](crm-schema.md).

### Lead card

Returned by `GET /opportunities` and pushed as `opportunity.updated`.

```json
{
  "id": "0f6c…",
  "revision": 4,
  "status": "open",
  "contact": {"id": "9a1e…", "display_name": "Meena Iyer", "primary_phone": "+919876543210"},
  "project": {"id": "51bd…", "name": "Grandstand"},
  "stage": {"id": "c2a0…", "name": "Contacted", "category": "contacted"},
  "owner": {"id": "77f3…", "name": "Anil Kumar"},
  "tags": ["Investor"],
  "key_facts": ["3.5 BHK"],
  "ai_state": {"code": "followup_scheduled", "purpose": "follow-up", "at": "2026-10-16T12:30:00Z"},
  "last_material": {"kind": "brochure", "status": "read"},
  "unread_messages": 0,
  "pending_suggestions": 1,
  "next_action_at": "2026-10-16T12:30:00Z",
  "last_activity_at": "2026-10-09T12:50:00Z"
}
```

`project` is null for a lead whose project is not known yet. `ai_state` is worked out by the server on every read and is never stored. When several states apply, the first in this order is returned:

| Code | Means | Extra fields |
|---|---|---|
| `do_not_contact` | The contact is on the do-not-contact list | |
| `ad_not_mapped` | There is no project, because the advertisement it came from has none | `ad_source_id` |
| `unassigned` | There is no owner | |
| `needs_approval` | A suggestion for this lead is waiting | `count` |
| `with_person` | A person has claimed the thread, or taken the work back from the AI | `user` |
| `paused` | The lead is paused | `until` |
| `ai_held` | The AI is held: a limit was reached, or a person held it | `until`, `reason` |
| `ai_call_due` | An AI call is due now | `purpose` |
| `followup_scheduled` | An approved AI call is scheduled | `purpose`, `at` |
| `none` | Nothing is pending | |

### Call options

Returned by `GET /opportunities/{id}/call-options`.

```json
{
  "allowed": [{"purpose": "follow-up", "label": "Brochure follow-up and site visit"}],
  "blocked": [{"purpose": "intro", "code": "ALREADY_COMPLETED"}],
  "blocked_for_all": null
}
```

The call types are the ones in the published call script; today those are `intro` and `follow-up`. When no call may start, `allowed` is empty and `blocked_for_all` gives one reason: `SUPPRESSED`, `LEAD_NOT_OPEN`, `NO_PROJECT`, `SOURCE_EXPIRED` (no published project or script version), `CALL_IN_PROGRESS`, `LIMIT_REACHED`, `AI_PAUSED`, `OUTSIDE_WORKING_HOURS` (outside the workspace's calling hours, or on a holiday), `DISPATCH_STOPPED` (the workspace's kill switch is on) or `NO_WORKER`. `POST /opportunities/{id}/calls` runs the same checks and fails with the same code.

### Timeline item

Returned by `GET /contacts/{id}/timeline`. Every item is a row of `events` with a short summary; the full record is fetched from its own route when opened.

```json
{
  "id": "e41b…",
  "type": "conversation.ended",
  "occurred_at": "2026-10-09T12:31:00Z",
  "actor": {"type": "ai", "id": "6d0c…"},
  "source": {"type": "conversation", "id": "6d0c…"},
  "summary": {
    "purpose": "intro",
    "duration_seconds": 134,
    "outcome": "BROCHURE_SENT",
    "text": "Asked the price of 3.5 BHK and whether GST is included. Agreed to receive the brochure on WhatsApp."
  },
  "simulated": false
}
```

### Message

```json
{
  "id": "b7d2…",
  "contact_id": "9a1e…",
  "direction": "out",
  "kind": "template",
  "template": {"name": "brochure_send", "language": "en", "params": ["Grandstand"]},
  "status": "read",
  "sent_at": "2026-10-09T12:32:04Z",
  "delivered_at": "2026-10-09T12:32:09Z",
  "read_at": "2026-10-09T12:50:11Z",
  "sender": {"type": "ai", "id": "6d0c…"},
  "action_request_id": "3c9e…",
  "client_message_id": null,
  "simulated": false
}
```

An inbound message also carries `classification` and `classification_confidence`. A status only ever moves forward: a "delivered" report that arrives after "read" is stored in `message_status_events` and changes nothing on the message.

### Suggestion

```json
{
  "id": "a3f0…",
  "revision": 1,
  "kind": "appointment",
  "status": "pending",
  "overdue": false,
  "contact": {"id": "4be7…", "display_name": "Kavita Shah"},
  "opportunity_id": "d19a…",
  "assignee_user_id": "77f3…",
  "proposed_action": {
    "type": "request_visit",
    "arguments": {"preferred_day": "2026-10-19", "preferred_window": "morning"}
  },
  "reason": "She asked for a site visit and named a day.",
  "evidence": [
    {"event_id": "f102…", "conversation_id": "88c1…", "turn_seq": 18,
     "text": "हां visit कर सकते हैं, Sunday morning ठीक रहेगा"}
  ],
  "considered": [{"type": "send_material", "note": "She did not ask for the price sheet"}],
  "blocked": [{"type": "schedule_followup", "reason": "Three contacts with this customer already today"}],
  "confidence": 0.86,
  "run_id": "5e2d…",
  "expires_at": "2026-10-13T12:12:00Z"
}
```

## Voice worker API

All under `/internal/v1`. None of these requests sits on the audio path: each is sent in the background with a short timeout. If the backend cannot be reached, the worker keeps the call going, keeps writing its local record as it does today, and sends what was missed afterwards.

When a call is created the backend issues a token for that one conversation and passes it to the worker in the dispatch. The worker sends it as a bearer token. It expires soon after the longest a call may last, and it opens nothing but the four routes for its own conversation.

| Method and path | What it does |
|---|---|
| `GET /conversations/{id}/context` | Returns everything the worker needs to run the call |
| `POST /conversations/{id}/events` | Stores a numbered batch of turns and engine events |
| `POST /conversations/{id}/actions` | Asks for an action that a spoken line promised |
| `POST /conversations/{id}/end` | Reports the outcome and closes the call |
| `POST /worker/heartbeat` | Says the worker is alive and how many calls it can take. Uses the worker's own service credential, not a conversation token |

**Context.** The `script` block is what `policy_plane` compiles today, now done in the backend from the pinned versions, so the worker no longer reads project files. The `lead` block is new.

```json
{
  "conversation_id": "88c1…",
  "purpose": "follow-up",
  "ownership_epoch": 0,
  "versions": {"project_version_id": "…", "playbook_version_id": "…"},
  "script": {
    "instructions": "…",
    "opening": "…",
    "lines": {"…": "…"},
    "endings": {"…": "…"},
    "answers": {"…": "…"},
    "pronunciations": {"…": "…"}
  },
  "lead": {
    "display_name": "Kavita Shah",
    "enquiry_source": "Meta ad",
    "materials": [{"kind": "brochure", "status": "read", "at": "2026-10-09T12:50:11Z"}],
    "last_summary": "…",
    "open_promises": [],
    "confirmed": {"bhk": "3.5"}
  },
  "max_seconds": 600
}
```

**Events.** Each item has a `seq` that rises by one within the conversation, a `kind` (`turn`, `state`, `metric`, `error`), a time, and its payload; a turn carries the speaker, the text, whether it was scripted or written by the model, and whether it was cut off. The answer is `{"stored_through": <seq>}`. A batch that was already stored is acknowledged and not stored twice, so the worker may resend freely.

**Actions.** The body is the action type, its arguments, an idempotency key, the `seq` of the turn that promised it, and the ownership epoch the worker holds. The answer is `202` with the request's id and status; the call never waits for the result. The worker may ask only for `send_material`, `request_visit`, `create_task`, `record_observation` and `suppress_contact`. A request carrying an old epoch is `OWNERSHIP_LOST`.

**End.** The body is the outcome, the reason the call ended, the last `seq` and the length. The backend closes the conversation and emits `conversation.ended`, which starts the post-call work. Events up to that last `seq` are still accepted afterwards, for a call that finished while the backend was unreachable.

## Webhooks

| Method and path | What it does |
|---|---|
| `GET /webhooks/whatsapp` | Answers the provider's one-time verification of the address |
| `POST /webhooks/whatsapp` | Receives incoming messages and status reports |

On each `POST`: check the provider's signature over the raw body; store the raw payload in `webhook_events` with a key that identifies duplicates; answer `200`; process it in the background worker. A payload whose signature fails is recorded as invalid and never processed. The phone number id in the payload finds the channel account, and through it the workspace.

Processing an incoming message finds or creates the contact by the sender's business-scoped user id and, when the payload has one, their number; when the two point at different contacts it creates an identity review task instead of guessing. It then stores the message, creates an enquiry when the message came from an advertisement, classifies it, and writes the events. Processing a status report adds a row to `message_status_events` and moves the message's status forward. A failure in a later step never loses the stored payload; a replay command reprocesses whatever has no processed time.

## Added while writing this spec

Writing the routes out one by one showed a few that the plan's summary table lacked. They are included above and have been added to that table.

| Route | Why it is needed |
|---|---|
| `POST /projects` | "Add a project" on the projects screen had nothing to call |
| `GET /project-versions/{id}`, `GET /playbook-versions`, `POST /playbook-versions`, `GET /playbook-versions/{id}` | A version and its check results could be created and published but not read |
| `GET /opportunities/counts` | The number on each pipeline column and "4 need you" cannot come from a paged list |
| `GET /me/plan`, `POST /me/plan/refresh` | The daily plan had a table and no route |
| `GET /ai/switches`, `GET /tenants/current` | The switches and the limits could be changed but not read |
| `GET /copilot/threads/{id}` | The assistant's conversation could not be reloaded |
| `POST /channel-accounts`, `PATCH /whatsapp/templates/{id}` | Found while writing the journey test (build plan task 0.2): nothing connected a WhatsApp number or said which template sends the brochure |
| `POST /me/password`, `POST /users/{id}/password-reset`, `GET /files/{id}/content` | Found while building phase 1: a password change had no route, an admin had no way to create the reset link they pass on, and a signed link needed a route to open |

## Left open

| Question | Proposed here |
|---|---|
| Revoking a published version: the status exists and no route sets it | Add `POST /project-versions/{id}/revoke` when the first wrong fact is published in testing |
| Whether the per-customer limits stop a person, or only the AI | Only the AI; a person sees the count |
| Session lifetimes, idempotency key retention, rate limits | The values in [Conventions](#conventions); rate limits set in phase 7 |
| Whether amounts of AI cost are shown in dollars or rupees | Stored in millionths of a dollar; shown in dollars until a conversion rate has a home in settings |
