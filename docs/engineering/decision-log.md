# Engineering Decision Log

The permanent record of engineering and product decisions for the CRM backend and the voice prototype.

Rules for this log:

- Record only decisions that an existing specification states explicitly, or that an authorised project decision-maker has confirmed.
- A reviewer's or an agent's recommendation is never recorded as `ACCEPTED`. It goes in as `PROPOSED` until someone with authority approves it.
- Status is one of:
  - `OPEN`: unresolved.
  - `PROPOSED`: a recommendation, or a choice made during the build that is awaiting approval.
  - `ACCEPTED`: confirmed.
  - `SUPERSEDED`: replaced. Name the row that replaced it.
- Never delete a row. To change a decision, add a new row and mark the old one `SUPERSEDED by D-xxx`.
- "Evidence" cites document paths with line numbers, review finding IDs (for example `P1-001`), or commits.

The decisions dated 2026-10-17 below are copied from the decision table in `docs/specs/crm-build-plan.md` (lines 17-34) as it stood at commit `f1ac393`. That table remains the source; this log mirrors it so that later changes can be traced.

| ID | Date | Decision | Context | Status | Evidence |
|---|---|---|---|---|---|
| D-001 | 2026-10-17 | Database: PostgreSQL 18, from Homebrew, on the developer's Mac | Phase 1 | ACCEPTED | `docs/specs/crm-build-plan.md:19`. `crm-backend.md:63` and the README say "17 or newer", which is compatible. The Phase 1 review ran on 16.15 (P1-017). |
| D-002 | 2026-10-17 | Database access: SQLAlchemy 2 ORM (async), psycopg 3, Alembic for migrations | Phase 1 | ACCEPTED | `crm-build-plan.md:20` |
| D-003 | 2026-10-17 | CRM code lives in `src/crm/` in this repository, sharing the Python environment and the lock file | Phase 1 | ACCEPTED | `crm-build-plan.md:21`; `crm-backend.md:39, 63` (one FastAPI modular monolith, Python 3.11+) |
| D-004 | 2026-10-17 | Ports: CRM API on 8100; the voice API keeps 8000 | Phase 1 | ACCEPTED | `crm-build-plan.md:22` |
| D-005 | 2026-10-17 | Sign-in by email and password, hashed with Argon2id | Phase 1 | ACCEPTED | `crm-build-plan.md:23` |
| D-006 | 2026-10-17 | Invitation and password-reset links are returned to an admin to pass on, until the backend can send email | Phase 1. See D-032: P1-001 shows these admin-issued links can be abused across workspaces | ACCEPTED | `crm-build-plan.md:24`; `crm-api.md:142, 144` |
| D-007 | 2026-10-17 | Every member sees every lead; only its owner or a manager changes it | Phase 1 | ACCEPTED | `crm-build-plan.md:25`; `crm-api.md:49` |
| D-008 | 2026-10-17 | File storage: a private folder outside version control, behind a storage interface; object storage once hosted | Phase 1 | ACCEPTED | `crm-build-plan.md:26` |
| D-009 | 2026-10-17 | Live updates between processes use PostgreSQL `LISTEN`/`NOTIFY`; no Redis and no message broker | Phase 1 | ACCEPTED | `crm-build-plan.md:27`; `crm-backend.md:39` |
| D-010 | 2026-10-17 | Phone numbers: the `phonenumbers` library, E.164, India as the default region | Phase 2 | ACCEPTED | `crm-build-plan.md:28` |
| D-011 | 2026-10-17 | A new lead goes to the workspace's default owner (a key in its settings); a manager reassigns | Phase 2 | ACCEPTED | `crm-build-plan.md:29`; `crm-schema.md` (default owner in `tenants.settings`) |
| D-012 | 2026-10-17 | WhatsApp through the company's own Meta business account; Meta's test number is enough for Phase 4 | Phase 4. The developer app is still waiting on the account owner (task 0.1). | ACCEPTED | `crm-build-plan.md:30, 81` |
| D-013 | 2026-10-17 | Public address for webhooks while developing: a tunnel to the developer's machine | Phase 4. The plan lists it as a default, not a decision. | PROPOSED | `crm-build-plan.md:31` ("Default") |
| D-014 | 2026-10-17 | Screens during the build: none until Phase 4 is done; then the inbox and the lead's timeline | The plan lists it as a default | PROPOSED | `crm-build-plan.md:33` ("Default"), `:9` |
| D-015 | 2026-10-17 | Model provider for the agent layer: Claude through Amazon Bedrock (processing in India) or Anthropic's API, behind one interface | Phase 5 | OPEN | `crm-build-plan.md:32` |
| D-016 | 2026-10-17 | Where the pilot runs: voice on Mac Studio machines; the backend on the same machine or a small Mumbai server with managed PostgreSQL | Phase 7 | OPEN | `crm-build-plan.md:34` |
| D-017 | 2026-10-17 | Scope throughout the build: one pilot workspace plus one synthetic workspace for isolation; browser calls only; WhatsApp to allowed test numbers only; synthetic contacts only | All phases | ACCEPTED | `crm-build-plan.md:9` |
| D-018 | 2026-10-18 | Task 1.1 deviation: module packages arrive with their first code, and the job runner moved to task 1.7 | Follows the `AGENTS.md` rule to add directories only when needed. Recorded during the build. | PROPOSED | `crm-build-plan.md:106`; review P1-020 |
| D-019 | 2026-10-26 | `users` and `sessions` are outside row-level security. Five cross-workspace lookups are `SECURITY DEFINER` functions owned by `crm_definer` (`NOLOGIN BYPASSRLS`). | Chosen while building Phase 1. The plan says "not yet reviewed by a person". The Phase 1 review found that these grant the application role SQL-level reach across workspaces (P1-004). | PROPOSED | `crm-build-plan.md:174-176`; `crm-schema.md:12-13`; `migrations/versions/0001_foundation.py:59-117, 352-358`; P1-004 |
| D-020 | 2026-10-26 | Append-only tables are enforced by grants: `crm_app` has only `SELECT` and `INSERT` on `audit_events` and `events`. The route wrapper refuses a successful write that wrote no audit row. | Chosen while building. Conflicts with `crm-schema.md:10`, which requires a trigger for "apart from …" tables (P1-018). | PROPOSED | `crm-build-plan.md:177`; `src/crm/platform/migration.py:16-29`; P1-018 |
| D-021 | 2026-10-26 | Idempotency keys apply to signed-in writes only; one-time secrets in a response are never stored, so a replay omits them | Chosen while building | PROPOSED | `crm-build-plan.md:178`; `src/crm/platform/idempotency.py:7-9` |
| D-022 | 2026-10-26 | Added routes: `POST /me/password`, `POST /users/{id}/password-reset`, `GET /files/{id}/content`; `POST /auth/password-reset/request` accepts and does nothing until email exists | Chosen while building; added to `crm-api.md` | PROPOSED | `crm-build-plan.md:179`; `crm-api.md:515` |
| D-023 | 2026-10-26 | Added columns: `events.position` (orders replay), `jobs.failed_at`, `files.purpose` | Chosen while building; added to `crm-schema.md` | PROPOSED | `crm-build-plan.md:180`; `crm-schema.md:571` |
| D-024 | 2026-10-26 | Known limit of replay: an event that commits after a later-numbered one is not replayed; "live delivery is unaffected" | The Phase 1 review showed that live delivery *is* affected (P1-002). The stated limit is inaccurate and needs a new decision (D-034). | PROPOSED | `crm-build-plan.md:181`; P1-002 |
| D-025 | — | What approve-everything covers. Proposed: the call summary and lead brief are written regardless; anything that changes a record or reaches a customer waits. | Settle in Phase 5 | OPEN | `crm-build-plan.md:470` |
| D-026 | — | Revoking a published version. Proposed: add the route when a wrong fact is first published in testing. | Settle in Phase 2 | OPEN | `crm-build-plan.md:471`; `crm-api.md:521` |
| D-027 | — | Rupees or dollars for AI cost. Proposed: dollars, until a conversion rate has a home in settings. | Settle in Phase 5 | OPEN | `crm-build-plan.md:472`; `crm-api.md:524` |
| D-028 | 2026-11-05 | Every engineering task has an archived prompt in `docs/engineering/prompts/` and a matching report in `docs/engineering/reviews/`, under the same file name | Set by the task instruction that created `docs/engineering/` | ACCEPTED | `docs/engineering/README.md`; `docs/engineering/prompts/phase-1-review.md` §6 |
| D-029 | 2026-11-05 | Phase 1 exit: the review recommends `PHASE 1 NOT APPROVED` until P1-001 to P1-005 and P1-015 are resolved and re-reviewed | A review recommendation only. The decision to start Phase 2 belongs to the project decision-maker. | PROPOSED | `docs/engineering/reviews/phase-1-review.md` §12-13 |
| D-030 | — | Is the Python/FastAPI CRM backend a confirmed change from the earlier Node.js direction for the CRM backend, or a prototype choice? | No document in the repository describes a Node.js CRM backend. `architecture.md:7` proposes Python and `crm-backend.md:39, 63` specify FastAPI (see D-003). The Node.js direction comes from outside the repository. Reversing it would discard Phase 1. | OPEN | `docs/specs/architecture.md:7`; `crm-backend.md:39, 63`; review §9 Q1 |
| D-031 | — | Telephony provider: Tata Smartflo, as the product direction says, or a SIP trunk through LiveKit SIP, as the reference audit recommends? And when? | The two sources conflict. Telephony is out of scope for now (`crm-backend.md:35`). The worker API in the spec is independent of transport (`crm-api.md:443-489`). No impact on Phase 1. | OPEN | `realestate-voice-agent-audit.md:23, 140, 188`; `crm-backend.md:35, 58`; review §9 Q2 |
| D-032 | — | Who may set or reset the credentials of a person who belongs to several workspaces, and whether workspace admins may issue reset links for invited-only memberships | Needed to fix P1-001 (CRITICAL). The specs are silent on users in several workspaces. | OPEN | P1-001; `crm-api.md:34, 142-144`; `crm-schema.md:12` |
| D-033 | 2026-11-05 | Give the job worker its own database role; restrict `crm_app` to definer functions for session and user lookups; revoke direct `SELECT`/`INSERT` on `sessions` and password hashes | A review recommendation to close P1-004. It would change D-019. | PROPOSED | P1-004; review §12 item 4 |
| D-034 | — | How the live stream orders delivery and replay so that events committing out of order are not lost | Replaces the inaccurate limit in D-024 once decided | OPEN | P1-002 |
| D-035 | — | Whether Phase 3 conversation tokens for the voice worker get a signing key separate from file links (`CRM_SIGNING_KEY`), or claims separated by purpose | Raised by the review's architectural question 4 | OPEN | `src/crm/settings.py:128-129`; `src/crm/platform/files.py:178-205`; `crm-build-plan.md:252, 259` |
| D-036 | — | Which document names the command and API routes: `contracts.md` (`POST /sessions`, …) or `crm-api.md` | `contracts.md:32` calls its names "proposed … not existing endpoints". `crm-api.md` currently appears authoritative for the CRM. | OPEN | `docs/specs/contracts.md:32`; `crm-api.md`; review §4, *Spec conflicts identified* |
| D-037 | — | The shape of live-stream messages: `id` as the events row id with `data` as the record (`crm-api.md`), or `id` as `events.position` with an envelope (implementation) | A conflict between the spec and the implementation | OPEN | P1-016; `crm-api.md:93`; `src/crm/platform/stream.py:302-336` |
| D-038 | — | A concurrent idempotent repeat: is it told to retry (`crm-build-plan.md:128`), or does it wait and get the replay (implementation)? | A conflict between the spec and the implementation | OPEN | P1-009; `src/crm/platform/idempotency.py:3-5` |
| D-039 | — | Verifying Phase 1 on the target PostgreSQL 18 | The review ran on 16.15 only | OPEN | P1-017 |
