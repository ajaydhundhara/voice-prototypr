# CRM Backend: Build Plan

Status: in progress. Phase 1 is built (tasks 1.1 to 1.9, coded and tested 2026-10-26, not yet reviewed). Task 0.1 waits only on the WhatsApp test account. Next is phase 2. This is the order in which to build the backend described in the [CRM backend plan](crm-backend.md), broken into tasks that each end in a check. What to build is defined elsewhere: tables in [crm-schema.md](crm-schema.md), routes in [crm-api.md](crm-api.md), screens in [crm-ui.md](crm-ui.md). This file adds the sequence, the setup, what each task must prove, and the few things the specifications were missing.

## Outcome

By the end of phase 4, the first journey runs through the API from an enquiry to a brochure delivered on a test phone, with the browser voice agent making the calls and the visit confirmed and completed. Phase 5 adds the AI's record of each call and the suggestions inbox, which completes the journey. Phase 6 gives a salesperson a working day through the API: daily plan, assistant, reply drafts, follow-ups. Phase 7 prepares it for a pilot.

Scope throughout: one pilot workspace, plus one synthetic workspace kept only to prove isolation; browser calls only; WhatsApp to allowed test numbers only; synthetic contacts only, never real customer data. No web screens are built before phase 4 is done.

## Before starting

### Decisions

Everything needed by phases 1 and 2 was decided on 2026-10-17. The later rows are defaults, so work does not wait on them.

| Decision | Choice | Needed by | Status |
|---|---|---|---|
| Database | PostgreSQL 18, from Homebrew, already running on this Mac | Phase 1 | Decided 2026-10-17 |
| Database access | The SQLAlchemy 2 ORM, async, with the psycopg 3 driver; Alembic for migrations | Phase 1 | Decided 2026-10-17 |
| Where the code lives | `src/crm/` in this repository, sharing the Python environment and the lock file | Phase 1 | Decided 2026-10-17 |
| Ports | CRM API on 8100; the voice API keeps 8000 | Phase 1 | Decided 2026-10-17 |
| Sign-in | Email and password, hashed with Argon2id | Phase 1 | Decided 2026-10-17 |
| Invitation and password-reset links | Returned to an admin to pass on, until the backend can send email | Phase 1 | Decided 2026-10-17 |
| Who can see a lead | Every member sees every lead; only its owner or a manager changes it | Phase 1 | Decided 2026-10-17 |
| File storage | A private folder outside version control, behind a storage interface; object storage once hosted | Phase 1 | Decided 2026-10-17 |
| Live updates between processes | PostgreSQL `LISTEN` and `NOTIFY`; no Redis and no message broker | Phase 1 | Decided 2026-10-17 |
| Phone numbers | The `phonenumbers` library, E.164, India as the default region | Phase 2 | Decided 2026-10-17 |
| Who gets a new lead | The workspace's default owner, set in its settings; a manager reassigns. Rules for spreading leads come later | Phase 2 | Decided 2026-10-17 |
| WhatsApp account | Your own company's Meta business account, through Meta directly. Meta's test number, sending to up to five confirmed phones, is enough for phase 4; business verification only when a real number is wanted | Set up now; needed in phase 4 | Decided 2026-10-17 |
| Public address for webhooks while developing | A tunnel to the developer's machine, as the browser harness already uses for remote tests | Phase 4 | Default |
| Model provider for the agent layer | Claude, through Amazon Bedrock with processing kept in India or through Anthropic's API, behind one interface | Phase 5 | Open |
| Screens during the build | None until phase 4 is done; then the inbox and the lead's timeline | After phase 4 | Default |
| Where the pilot runs | Voice on Mac Studio machines; the backend on the same machine or on a small server in Mumbai with managed PostgreSQL | Phase 7 | Open |

### How the work is done

- Each task lands with its tests. The existing voice tests keep passing, and the browser harness works at every commit.
- Database tests run against real PostgreSQL as the application role, never as a superuser or the owner of the tables.
- The first journey is one test module, written in phase 0 with every step marked as expected to fail. A step's mark is removed in the task that makes it pass, and the test then stays green.
- Every route is listed in one route-table test that checks sign-in, role and the answer for another workspace's record. A new route cannot skip those checks unnoticed.
- `ruff` and `pytest` pass before each commit. Commits are small, about one per task. Commands go into the README only after they have been run.
- No secrets in the repository: placeholders go in `.env.example`, and WhatsApp credentials are stored encrypted with a key taken from the environment.
- A column that refers to a table from a later phase gets its foreign key in that later phase's migration.

### What is reused

| Existing code | Used for |
|---|---|
| `policy_plane` models, `load_project`, `check`, `freshness` | Validating imported project and call-script versions; the price freshness rule |
| `policy_plane.prompt.instructions_for` and `policy_plane.script` | Compiling a call in the backend from the pinned versions instead of from files |
| The `voice_plane` worker, engine and fake engine | The call itself; the fake engine drives the worker's contract tests |
| `voice_plane.observe.CallRecord` and the `.calls/` records | The worker's local buffer while the backend is unreachable, replayed afterwards |
| `projects/ats-homekraft/` | The first project version and call-script version to import |
| The origin check and settings pattern in `voice_plane` | The same conventions in the CRM API |

## Phases at a glance

| Phase | Builds | New tables | Journey steps that pass | Relative size |
|---|---|---|---|---|
| 0 | The contract and the journey test | None | None; all fail for the right reason | Small |
| 1 | Foundation | 11 | None; the isolation test passes | Large |
| 2 | CRM core | 25 | 1 | Large |
| 3 | Voice integration | 3 | 2, 3, 4 | Medium |
| 4 | Actions and WhatsApp | 7 | 5, 8, 9, 10 | Large |
| 5 | Agent layer, first version | 8 | 6, 7 | Medium |
| 6 | Assistant, drafts and monitors | 6 | The working day | Large |
| 7 | Hardening and MCP | None | The delivery-plan scenarios that apply | Medium |

The journey steps are the ten in [The first journey](crm-backend.md#the-first-journey). Sizes are relative to each other, not estimates of time.

## Phase 0: the contract and the journey test

### 0.1 Settle the decisions

- Accept or change each default in [Decisions](#decisions).
- Set up WhatsApp for development: a Meta business account for your company; a Meta developer app with the WhatsApp product, which comes with a test business account and a test number; and up to five test phones, each confirmed with a code sent to it on WhatsApp. Business verification is not needed for this.

**Done when:** every row needed by phases 1 and 2 has an answer, and the developer app exists with its test number and at least one confirmed test phone.

Status: decisions recorded on 2026-10-17. The WhatsApp developer app is waiting on the account owner. Phase 1 does not depend on it, so work continues with 0.2.

### 0.2 Write the first journey as tests

- `tests/crm/test_first_journey.py`: one test per journey step, made through the HTTP API.
- A fake voice worker that posts scripted turns, events, actions and the end through `/internal/v1`, and a fake WhatsApp provider that accepts sends and lets a test deliver webhooks.
- Fixtures: synthetic contacts on test numbers, and the Grandstand files as the project.
- Every step marked as expected to fail, strictly, so a step that starts passing early is noticed.

**Done when:** the module runs and each step fails because a route does not exist yet, not because of a fixture error.

Status: done on 2026-10-17. The kit is in `tests/crm/journey/`; it reaches the backend through one hook, `crm.testing.backend`, whose contract is written in `tests/crm/journey/backend.py`. The 13 tests cover the ten steps, the failed-brochure branch of step 5, both halves of step 10, and the second way in from a Click-to-WhatsApp ad. Each is marked to fail only with `JourneyIncomplete`, so a bug in the kit or a crash in the backend fails the run, and the summary after each run lists where every unfinished step stops. Today every step stops because the `crm` package does not exist; a kit test runs every step against a backend with no routes and shows each stopping at the first route it needs, `POST /v1/auth/login`. The kit's own 15 tests pass.

## Phase 1: foundation

### 1.1 Package and settings

- `src/crm/`: `api.py` (the application), `worker.py` (the job runner), `settings.py` (settings prefixed `CRM_`), `db.py`, and one package per module: identity, catalog, crm, conversations, actions, channels, agents, platform.
- Add SQLAlchemy, Alembic, psycopg, argon2-cffi and python-multipart to `requirements.in` and regenerate the lock; later phases add their own dependencies the same way.
- Include `crm*` in the package list in `pyproject.toml`. Add `scripts/run-crm-api` and `scripts/run-crm-worker`, and the new settings to `.env.example` as placeholders.
- Settings fail closed: the API and the job worker refuse to start when a secret they need is missing, and name it. No check is skipped because a token is unset.
- `crm/testing.py` with the `backend` hook the journey test opens, following the contract in `tests/crm/journey/backend.py`. Task 1.5 fills in `create_workspace` and task 1.7 `run_pending_jobs`.

**Done when:** `GET /health` reports whether the database is reachable; starting without a required secret stops with a message naming it; `ruff` and the whole test suite pass.

Status: done on 2026-10-18. `src/crm/` has `settings.py`, `db.py`, `api.py` and the test hook `testing.py`; `scripts/run-crm-api` starts it. Two parts of the task were moved rather than built empty, following the repository rule to add directories only when they are needed: the job runner, `crm/worker.py` and `scripts/run-crm-worker`, arrives with task 1.7, and each module package arrives with the first task that puts code in it. The journey now stops at `create_workspace`, which task 1.5 adds.

### 1.2 Database, roles and migrations

- `scripts/crm-db` creates two roles and the development and test databases, with the `citext` and `pg_trgm` extensions. One role owns the tables and runs migrations; the application role owns nothing and cannot bypass row-level security.
- Alembic in `migrations/`, run as the owner.
- A test fixture builds the test database from the migrations once per run and empties the tables between tests. Before touching anything it checks that it is connected to the test database by name, and stops otherwise.

**Done when:** an empty database migrates to the latest version; the application role can neither create a table nor turn row-level security off; pointing the tests at the development database stops them before anything is emptied.

### 1.3 Workspace isolation

- A migration helper for business tables: `tenant_id`, foreign keys that include it, row-level security enabled and forced, and one policy with both `USING` and `WITH CHECK` on the current workspace setting.
- Each request runs in one transaction that first calls `set_config('app.tenant_id', …, true)` with the workspace from the session. Nothing else sets it; the job worker sets it for each job.
- A test that finds every table with a `tenant_id` column and fails if it has no forced policy.
- A second migration helper for append-only tables: no `UPDATE` or `DELETE` right for the application role, or a trigger that allows only the named columns where the schema says "apart from …". A test fails for any table marked append-only in the schema that lacks it.

**Done when:** with two seeded workspaces, plain SQL as the application role sees only the current workspace's rows, and writing a row for the other workspace fails.

### 1.4 Request conventions

- The error shape and codes from the API spec, request ids, and the origin check.
- Idempotency: the `idempotency_keys` table, which this plan adds to the schema. A repeat with the same key and body returns the stored response; a different body is `IDEMPOTENCY_CONFLICT`; a repeat that arrives while the first is still running is told to retry.
- `expected_revision` on updates, cursor pagination, and rejecting unknown query parameters.

**Done when:** a repeated request creates no second row and returns the first response; a stale revision returns `STALE_REVISION` with the current one; a misspelled filter returns `422`.

### 1.5 Sign-in, members and roles

- Users, memberships, sessions and one-time links. Argon2id hashes, the session cookie, and session expiry when idle and at a maximum age. Invitation and password-reset links are returned to an admin to pass on.
- Each route declares the roles that may call it.
- `GET /me`, `GET` and `POST /users`, `PATCH /users/{id}`, `GET` and `PATCH /tenants/current`, and the sign-in routes.
- `python -m crm.seed` creates the development workspace and its members, with passwords from the developer's `.env`, and the second, synthetic workspace.

**Done when:** a member signs in and out; a password change ends their other sessions; the last admin cannot be removed.

### 1.6 Audit and the event history

- An `audit_events` row is written in the same transaction as each change.
- `events` rows are appended the same way, each followed by a `NOTIFY` carrying the event's id.
- The route-table test: every route declares its roles; without sign-in the answer is `401`; with another workspace's id it is `404`.

**Done when:** every write so far produces exactly one audit row, and the route-table test covers every route.

### 1.7 Background jobs

- `jobs` with leases taken by `FOR UPDATE SKIP LOCKED`, retry with backoff, a maximum number of attempts, and a final failed state.
- A job is added in the same transaction as the change that causes it, which makes the jobs table the outbox.
- `python -m crm.worker` runs the jobs, each inside its own workspace.

**Done when:** two workers never take the same job; a job whose worker died runs again once its lease ends; a job added in a transaction that rolled back never runs.

### 1.8 Files

- `POST /files` with size and type limits, the storage interface, and the private development folder, ignored by Git.
- `GET /files/{id}/url` returns a short-lived signed link, served by the API.

**Done when:** a file uploaded in one workspace cannot be fetched from the other, and an expired link is refused.

### 1.9 The live stream

- `GET /v1/stream` as server-sent events. The API process listens for notifications and passes each event to the open streams allowed to see it.
- Reconnecting with `Last-Event-ID` replays what was missed; a reconnect from too far back gets `resync`.

**Done when:** a change made by one session, or by the job worker, reaches another session's stream within a second, and a reconnect replays what it missed.

**Phase 1 checkpoint:** the isolation test passes across every table and route, and jobs and the stream work across processes.

Status of tasks 1.2 to 1.9: coded on 2026-10-26, with tests for each task's "done when" in `tests/crm/` (`test_database`, `test_conventions`, `test_identity`, `test_seed`, `test_routes`, `test_jobs`, `test_files`, `test_stream`); the whole suite passes against the local `crm_test` database, and the real API and worker were started once against the development database. Not yet reviewed by a person. The journey now passes sign-in and the workspace settings and stops at `POST /v1/projects` (phase 2). Choices made while building, recorded in the specs:

- `users` and `sessions` stay outside row security, as the schema says. The five lookups that must cross workspaces (sign-in memberships, one-time links, a workspace by slug, leasing and failing jobs) are `SECURITY DEFINER` functions owned by `crm_definer`, a role that cannot sign in. Row security is forced, so even the owner role sees nothing until it names a workspace.
- Append-only is enforced by grants: the application role has only `SELECT` and `INSERT` on `audit_events` and `events`. The route wrapper refuses a successful write that wrote no audit row.
- Idempotency keys apply to signed-in writes; sign-in and the one-time-link routes have no actor to key them by. A response's one-time secret (an invitation or reset link) is never stored, so a replay omits it.
- Added routes: `POST /me/password`, `POST /users/{id}/password-reset` and `GET /files/{id}/content`. `POST /auth/password-reset/request` accepts and does nothing until the backend can send email.
- Added columns: `events.position` (orders replay), `jobs.failed_at`, `files.purpose`.
- Known limit of replay: an event that commits after a later-numbered one, while its browser is disconnected, is not replayed. Live delivery is unaffected; the window is a few milliseconds.

## Phase 2: CRM core

### 2.1 Projects and call-script versions

- `POST /projects`; import, read, validate and publish versions; reconfirm prices; the same set for call-script versions.
- Validation uses `policy_plane`'s models and `check`, and stores the results on the version. Publishing is for approvers, and supersedes the previous version in the same transaction.
- Freshness uses `policy_plane`'s rule, counting from the later of the version's own date and its latest reconfirmation.
- The seed imports `projects/ats-homekraft/` as the first published versions of Grandstand and its call script.

**Done when:** Grandstand imports, passes its checks and publishes; a call compiled from the published versions is byte-identical to what the worker compiles from the files today; reconfirming moves the quote-until date without creating a version.

### 2.2 Materials

- Materials and their versions: create, upload, approve, and the `sendable` filter. The WhatsApp copy of a file comes in phase 4.

**Done when:** only an approved version is ever listed as sendable.

### 2.3 Contacts

- Contacts and contact points stored as E.164, with the duplicate check; search by name and by the digits of a number; the profile; merging.
- Consents, do-not-contact (lifted only by a manager, with evidence), notes hidden from the AI by default, tags and bulk tagging with a result for each item.
- Observations: adding or correcting a value supersedes the earlier one and keeps it.

**Done when:** a number typed as `98765 43210` and as `+91 9876543210` is the same contact; after a merge the history of both appears under the one kept.

### 2.4 Pipeline and leads

- The default pipeline, seeded with the eight stages and their fixed categories, and the lost reasons.
- Leads with or without a project; stage moves recorded in `stage_changes`; a won stage needs a booking reference and unit; a lost stage needs one of the lost reasons; pausing.
- The list with card fields, the per-stage counts, and the AI states that already have data: do not contact, unassigned, paused. The others are added as their data arrives in later phases.
- `action_requests` is created here and only records requests; nothing is sent until phase 4.

**Done when:** the pipeline routes return the pilot's leads, with counts, for any combination of filters.

### 2.5 Enquiries and imports

- `POST /enquiries` finds or creates the contact, opens a lead unless one is already open for that project, assigns the default owner, and keeps the consent wording. An enquiry from someone on the do-not-contact list is stored, shown as blocked, and opens nothing.
- Imports of CSV and Excel files with a column mapping, run as a job, keeping the result for every row.

**Done when:** journey step 1 passes, and importing the same file twice creates nothing the second time.

### 2.6 Tasks and visits

- Tasks; visit requests and appointments with confirm, complete, did-not-come and cancel.
- Confirming moves the lead to the appointment stage and records an action request for the confirmation message; completing moves it to the visited stage.

**Done when:** each move between stages caused by a visit is recorded with its reason, and the confirmation is waiting as an action request.

### 2.7 Timeline, search and counts

- The timeline read from `events`, with one cursor and the kind filter; search across people and leads; `contact_stats`; `GET /me/badges`.

**Done when:** every change made in this phase appears on the contact's timeline in order, and paging through it returns each item exactly once.

**Phase 2 checkpoint:** journey step 1. An enquiry becomes a contact and a lead that can be moved, assigned and found.

## Phase 3: voice integration

### 3.1 Compile calls in the backend

- One function takes the pinned project version, the pinned call-script version, the lead's details and the time, and returns the context described in the API spec, using `policy_plane` as it is.
- The lead's details form a separate section of the instructions: where the enquiry came from, materials sent and whether they arrived, the last summary, open promises, confirmed preferences. A lead with no details compiles exactly as a call does today.

**Done when:** the byte-identical check from 2.1 still passes for a lead with no details, and a lead's enquiry source appears in its compiled instructions.

### 3.2 Start a call

- `GET /opportunities/{id}/call-options` with every blocking reason, including the workspace's calling hours and holidays, its daily call limit and its kill switch.
- The same checks run again immediately before the dispatch, with the pause switch, so a call queued before a pause or a holiday is not placed.
- `POST /opportunities/{id}/calls`: the same checks; a conversation with its pinned versions; a signed token for that conversation, which needs no table; a LiveKit room; and a worker dispatch carrying the conversation id and token. The response holds the join details for the customer-side browser.

**Done when:** each blocking reason has a test, and a second start while a call is live returns `CALL_IN_PROGRESS`.

### 3.3 The worker's internal routes

- Context; events, stored by sequence number with repeats ignored; actions, stored as action requests; the end, which records the outcome, sets the first-contact time, moves a new lead to Contacted after its first two-way call, and emits `conversation.ended`.
- The heartbeat, authenticated with the voice worker's service secret from the settings, as the browser harness's internal secret works today. A worker serves every workspace, so the secret belongs to no workspace.

**Done when:** in contract tests with the fake engine, a whole scripted call is stored with its turns in order; resending any batch changes nothing; a token for one conversation is refused on another.

### 3.4 Switch the worker

- A CRM mode for the worker: the dispatch names a conversation; the worker fetches its context, posts events in small batches in the background with short timeouts, keeps writing its `.calls` record and sends what was missed once the backend answers again, and posts its actions and the end.
- When the reply model's turn is rejected and a safe line is spoken instead, the turn carries the reason: missing or invalid JSON, a schema failure, a disallowed action, too long, or a timeout.
- The file mode stays for development (`PROJECT_DIR`), chosen by a setting.

**Done when:** stopping the CRM API in the middle of a call does not interrupt the call, and once the API is back the whole transcript is stored.

### 3.5 Calls in the CRM

- Listing and reading calls, the live stream of one call, ending a call from the API by closing its room, correcting an outcome, and logging a call a person made from their own phone. Calls join search and the timeline.
- Until phase 5 adds `interventions`, a corrected outcome is recorded in `events` and `audit_events`.

**Done when:** journey steps 2, 3 and 4 pass with the fake worker, and ending a call through the API ends it for the worker.

### 3.6 The customer side for testing

- The browser harness page gets a join mode: it opens the join link from the start-call response, so a tester can answer as the customer.

**Done when:** a tester answers a Grandstand call started from the CRM; the transcript and outcome appear on the lead's timeline; and, checked by ear, the agent can say where the enquiry came from.

### 3.7 Investigation commands

- Read-only commands beside today's `python -m voice_plane.calls`: one call with its turns, events and actions; one contact's history; and a database query. They connect as a read-only role, in read-only transactions with a statement timeout.

**Done when:** each command answers against the development database, and an attempt to write through any of them fails.

**Phase 3 checkpoint:** a browser call started from a lead appears as a conversation with its transcript and outcome, and an outage of the backend does not interrupt the call.

## Phase 4: actions and WhatsApp

### 4.1 Action ledger and checks

- The action types and their argument schemas, and the checks for each request: do-not-contact, consent, the messaging window, the per-customer limits for the AI, approved material, the test-number list outside production, and the ownership epoch. Each check and its result is stored on the request, with why it was allowed.
- Execution by jobs. A request the provider never confirmed ends as `unknown` and is reconciled, never retried blindly.
- `POST /actions`, the list, one request, and cancel.

**Done when:** each check refuses with its own code in a test, and a provider timeout ends as `unknown` and is then reconciled.

### 4.2 WhatsApp adapter

- One provider interface, with the Meta Cloud API behind it and a fake for tests. Channel accounts with encrypted credentials; template sync; media uploads, tracked to their expiry and uploaded again before it.
- Avoid the two defects recorded from the earlier backend: a template button keeps its original position, and the registration PIN is stored encrypted.

**Done when:** templates sync from the test account, and an uploaded file is reused until shortly before its copy expires.

### 4.3 Sending

- `POST /contacts/{id}/messages` with the browser's message id; template and material sends; retrying a failed message.
- Do-not-contact is checked again immediately before handing a message to the provider.

**Done when:** a double-clicked send produces one message, and an opt-out recorded after a send was queued stops it.

### 4.4 Webhook intake

- Verification of the address; the signature checked over the raw body; the payload stored before answering; duplicates ignored; processing by the job worker; statuses that only move forward; a replay command for anything unprocessed.

**Done when:** recorded payloads, including duplicates and statuses that arrive out of order, end in the right state, and a payload with a bad signature is stored as invalid and never processed.

### 4.5 Incoming messages and advertisements

- Contacts found or created by the sender's business-scoped user id (BSUID) and, when the payload has one, the number; inbox threads; read state; the messaging window kept in `contact_stats`. Check Meta's current webhook reference for the field names, and update the fake WhatsApp in the journey kit to send the id.
- When the id and the number point at different contacts, an identity review task is created; a person merges them with `POST /contacts/{id}/merge`. Nothing merges on its own.
- Click-to-WhatsApp referrals create the ad source and the enquiry; the lead waits without a project until someone assigns the ad.
- An opt-out keyword suppresses the contact at once. This is a fixed rule; the model-based classifier comes in phase 6.

**Done when:** a first message from an unknown number through an unassigned ad becomes a lead labelled "Ad not mapped", and assigning the ad completes its enquiry; a customer known only by their WhatsApp user id can be replied to; an id and a number that disagree produce a review task, not a merge.

### 4.6 Delivery outcomes

- A failed brochure creates a task for the lead's owner; the status of each material sent goes into the next call's context; the visit confirmations recorded since phase 2 are now sent.

**Done when:** journey steps 5, 8, 9 and 10 pass with the fake provider, and on a real test phone the brochure promised in a call arrives, with the timeline showing sent, delivered and read.

**Phase 4 checkpoint:** a brochure promised in a call reaches a test phone, its delivery shows on the timeline, and an opt-out blocks the send.

## Phase 5: agent layer, first version

### 5.1 Model client and run records

- One interface, the chosen provider behind it, and a fake for tests. Prompts kept as versioned files in the repository; structured output for everything that becomes data; the fixed instructions cached.
- Every run and every step recorded with the model, prompt version, tokens and cost.
- Shadow runs: an agent can have a candidate prompt or model version that runs beside the live one for the same trigger. Its output is stored and compared with the live run, it never creates a suggestion or action, and an error in it changes nothing.
- A prompt in use changes only through a new version file, never in place.

**Done when:** any suggestion can be traced to the exact prompt version and model output that produced it, and a shadow version's runs can be listed with how often they agreed with the live one and with what people approved.

### 5.2 Post-call workflow

- When a call ends: the summary; observations, each with the turns that support it, marked as AI inferred; a check that the recorded outcome matches what was said; and suggestions, each with its decision record of what was considered and what was blocked.

**Done when:** journey step 6 passes with the fake model.

### 5.3 Suggestions inbox

- Listing, approving, editing and rejecting with a reason label. Approval creates the action request, allowed by a person. Edits and rejections are stored as interventions, and so are the outcome corrections from phase 3 from now on.
- A new message or call from the customer supersedes the pending suggestions; suggestions expire; each belongs to the lead's owner by default.

**Done when:** approving the same suggestion twice does nothing the second time, and a new customer message supersedes the pending ones.

### 5.4 Switches and autonomy settings

- The two workspace switches: approve everything, on by default; pause, with a reason, letting a call in progress finish. The autonomy setting per action type, with the rows that are fixed at "always a person". Both enforced in the action checks.
- Settle what approve-everything covers, which the screens spec lists as an open point.

**Done when:** with approve-everything on, nothing the AI proposes reaches a customer or changes a record until a person approves it.

### 5.5 Lead briefs

- The brief is rewritten after a change, marked stale when something changes after it was written, and included in the next call's context.

**Done when:** journey step 7 passes: the follow-up call's context includes whether the brochure arrived and what the customer asked before.

### 5.6 Evaluation

- A set of synthetic test calls, each with the summary, observations and suggestions a careful person would produce. Code checks for exact values and evidence links; a model grader for summary quality, checked against human judgement; a runner used on demand that reports its cost.
- Each case is cut at a point in time, and decisions are judged only on what was known by then.
- Besides exact values, the runner reports sales behaviour: chasing too hard or too little, repeated actions, looping, closing too early, a missed handoff. Each assertion is a hard failure or a warning. One command compares two runs.
- Interventions captured in the inbox can be exported as new cases.

**Done when:** the real model passes the bar set for this set.

**Phase 5 checkpoint:** after a test call the summary, preferences and suggestions appear, and the evaluation passes.

## Phase 6: assistant, drafts and monitors

### 6.1 Tools and the assistant

- The tool registry from the backend plan: read tools and propose tools, with the workspace and user taken from the server. Assistant threads with streamed answers; a proposed change is confirmed through `POST /actions`.

### 6.2 Classification and reply drafts

- Incoming messages classified by fixed rules first, then by the model with a confidence floor. An unavailable, failed or unsure result is "indeterminate" and blocks anything automatic.
- Reply drafts as suggestions, grounded in the published facts and naming their source.

### 6.3 Follow-ups and the daily plan

- Follow-up rules, AI calls due, the guard that turns a long-overdue follow-up into a suggestion, the daily plan, and the monitor for promises nobody has kept.

### 6.4 Fatigue, dispatch and notifications

- The per-customer limits and automatic holds, AI dispatch for a lead, the rules by which the AI steps back when a person takes over, notifications and push devices.

### 6.5 Reports

- The funnel, activity and AI reports, leaving out simulated data.

**Phase 6 checkpoint:** a salesperson's day as the screens spec describes it can be run through API tests: the morning plan, tasks, due AI calls, inbox drafts, and approvals.

## Phase 7: hardening and MCP

- An MCP server over the same tool registry, using OAuth and each user's own permissions.
- Rate limits and quotas; retention and deletion for each kind of data; backups with a tested restore; tracing.
- Load tests for the CRM API, and for the voice side by replaying recorded calls together, to measure how many calls one machine carries before replies slow down.
- Fair dispatch: when calls from several workspaces wait for the voice machines, they are taken from the workspaces in turn, and the length of one workspace's queue never gives it more turns.
- Running on the Mac Studio machines: one launchd job for each model server and for the CRM processes; a model server that is switched off exits cleanly so launchd does not restart it; and a profile check that refuses to start production settings on a development machine, or the reverse.
- The delivery-plan scenarios P01 to P20 that apply to the backend.

**Phase 7 checkpoint:** those scenarios pass against the backend, and the restore and deletion tests pass.

## Alongside the phases: the voice agent

Two changes to the voice agent, independent of the CRM. Decide each from recorded calls, reviewed with `python -m voice_plane.calls`, as with earlier fixes.

### V.1 A shorter silence wait where a short answer is expected

- The silence that ends a turn is a fixed 600 ms today. Where the script expects a short answer (a yes or no, a day), end the turn after about 300 ms, and accept short answers such as "हां".

**Done when:** on recorded and replayed calls, reply time on those turns falls, and no caller is cut off in the middle of a sentence.

### V.2 Re-prompt a silent caller

- After about 4 seconds without speech, the agent says a short nudge from the call script. The same line is not repeated twice in a row, and after two silent or unintelligible turns the call ends politely with an outcome that says so.

**Done when:** a test call left silent hears the nudge and then a polite close, and the outcome is recorded.

## Tables by phase

| Phase | Tables |
|---|---|
| 1 | `tenants`, `users`, `memberships`, `sessions`, `api_tokens`, `user_tokens`, `audit_events`, `files`, `jobs`, `events`, `idempotency_keys` |
| 2 | `projects`, `project_versions`, `reconfirmations`, `playbook_versions`, `materials`, `material_versions`, `contacts`, `contact_points`, `consents`, `suppressions`, `enquiries`, `imports`, `pipelines`, `pipeline_stages`, `opportunities`, `lost_reasons`, `stage_changes`, `observations`, `tasks`, `appointments`, `notes`, `tags`, `taggings`, `contact_stats`, `action_requests` |
| 3 | `conversations`, `turns`, `conversation_events` |
| 4 | `messages`, `message_status_events`, `webhook_events`, `channel_accounts`, `whatsapp_templates`, `ad_sources`, `thread_reads` |
| 5 | `agent_runs`, `agent_steps`, `suggestions`, `interventions`, `ai_switches`, `autonomy_policies`, `briefs`, `summaries` |
| 6 | `copilot_threads`, `copilot_messages`, `followup_rules`, `ai_dispatch`, `notifications`, `push_devices` |

That is all 60 tables in the schema: the 59 from before, plus `idempotency_keys`.

## Changes to the other specifications found while planning

| Change | Where it is recorded |
|---|---|
| The `idempotency_keys` table. The conventions require replaying a repeated write, and nothing stored the first response | Added to [crm-schema.md](crm-schema.md) |
| `action_requests` arrives in phase 2, because confirming a visit records a message before WhatsApp exists | This plan |
| Journey steps 8, 9 and 10 pass at the end of phase 4, and step 7 in phase 5. The backend plan had the journey completing in phase 6 | [crm-backend.md](crm-backend.md#development-phases) updated |
| A corrected call outcome is recorded in `events` and `audit_events` until phase 5 adds `interventions` | This plan |
| The worker's token for one conversation is signed and needs no table; its heartbeat uses a service secret from the settings, since a worker serves every workspace | This plan; consistent with [crm-api.md](crm-api.md#voice-worker-api) |
| Concepts adopted from the 2026-10-18 review of the earlier systems' notes ([reference-review.md](reference-review.md)): failing closed on missing secrets, a guard on the test database, database-enforced append-only tables, call dispatch controls, fallback reasons, investigation commands, contacts by WhatsApp user id, shadow runs, evaluation metrics, fair dispatch and launchd jobs | Tasks 1.1, 1.2, 1.3, 3.2, 3.4, 3.7, 4.5, 5.1, 5.6 and 7, and V.1 and V.2; [crm-backend.md](crm-backend.md), [crm-schema.md](crm-schema.md), [crm-api.md](crm-api.md), [crm-ui.md](crm-ui.md) |
| Building phase 1 added three routes, three columns and five cross-workspace lookup functions | [crm-api.md](crm-api.md), [crm-schema.md](crm-schema.md); this plan's phase 1 status |
| Connecting a WhatsApp number had no route, and nothing set which template is used for what. Found while writing the journey test | `POST /channel-accounts` and `PATCH /whatsapp/templates/{id}` added to [crm-api.md](crm-api.md#chat) and the backend plan |
| The default owner of new leads needed a home | A key in `tenants.settings`, noted in [crm-schema.md](crm-schema.md) |

## Open points to settle during the build

| Point | Settle in | Proposed |
|---|---|---|
| What approve-everything covers | Phase 5 | The call summary and the lead brief are written regardless; anything that changes a record or reaches a customer waits |
| Revoking a published version | Phase 2 | Add the route when a wrong fact is first published in testing |
| Rupees or dollars for AI cost | Phase 5 | Dollars, until a conversion rate has a home in the settings |

The immediate next task is 0.1.
