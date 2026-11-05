# Review: CRM Backend Phase 1 (Foundation)

| | |
|---|---|
| Review date | 2026-11-05 |
| Branch | `crm-backend` (tracking `origin/crm-backend`, up to date at review start) |
| Reviewed commit | `f1ac393fc86f341a2bdc7ac7f76d66e22323393a`, "CRM backend" (2026-10-29) |
| Working tree at start | Clean (`git status`: nothing to commit). No uncommitted or unrelated changes were present, so none were touched. |
| Primary reference | [`docs/specs/crm-build-plan.md`](../../specs/crm-build-plan.md), Phase 1, tasks 1.1 to 1.9 |
| Prompt | [`../prompts/phase-1-review.md`](../prompts/phase-1-review.md) |
| Reviewer | Claude Code, an automated review. No person has reviewed this report yet. |

**How to read this report.** Statements marked **Verified** were confirmed by running code against a real PostgreSQL database as the application role (`crm_app`). Those marked **Inspection** come from reading the source and were not executed. **Recommendation** marks a proposal that has not been approved. The [decision log](../decision-log.md) records which choices are approved and which are still open.

---

## 1. Executive summary

Phase 1 is substantially built, and much of it is well made. Row-level security is enabled and forced on every workspace table. The application role cannot bypass or disable it. A missing or malformed workspace setting fails closed. Migrations build a fresh database and cycle down and up cleanly. Settings refuse to start without their secrets. The route wrapper enforces access declarations, idempotency keys and one audit row per write. All 72 CRM tests pass against PostgreSQL 16, and `ruff` is clean.

The review nevertheless found defects that block Phase 2:

- **CRITICAL, P1-001.** An admin of any workspace can take over the account of a member of another workspace and sign in there. The steps are: invite the person's email, mint a password-reset link for the resulting "invited" membership, set a new password, and sign in to the victim's workspace. This was run end to end.
- **HIGH, P1-002.** The live stream silently drops an event whose transaction commits after a later-numbered event. The build plan says live delivery is unaffected by this ordering limit; that statement is wrong. The web app is specified to change only on stream events (`crm-ui.md:40`), so a dropped event leaves its screen stale with no way to recover.
- **HIGH, P1-003.** A member who has been removed, or whose session was revoked, keeps receiving their workspace's live stream until they disconnect.
- **HIGH, P1-004.** Isolation at the database level has gaps. The application role can read every workspace's password hashes and sessions, insert sessions, and call `crm_lease_jobs` to read and lease other workspaces' jobs whatever the current workspace setting is. The API and the worker share this role.

The review also found 4 MEDIUM, 8 LOW and 6 INFO findings, listed in §4.

**Recommendation: `PHASE 1 NOT APPROVED`** (see §13). Isolation across workspaces, the Phase 1 checkpoint, does not hold through every route, and the live stream does not meet task 1.9 under concurrent writes.

---

## 2. Phase 1 task-by-task status

| Task | Requirement ("done when") | Implementation | Tests | Status | Findings |
|---|---|---|---|---|---|
| 1.1 Package and settings | `GET /health` reports DB reachability; missing secret stops start-up with its name; `ruff` and the whole suite pass | `src/crm/settings.py`, `api.py`, `db.py`, `testing.py`; `scripts/run-crm-api`, `run-crm-worker`; `.env.example` | `tests/crm/test_app.py` (6 pass when PostgreSQL is reachable) | **PARTIAL** | Health and fail-closed start-up **verified** for both the API and the worker. `ruff` passes. In this environment the whole suite does *not* pass: one voice test fails, and it fails at the parent commit too (P1-019). Module packages were deferred, which is documented (P1-020). `CRM_PASSWORD_HASHING=fast` has no production guard (P1-013). |
| 1.2 Database, roles, migrations | Empty DB migrates to latest; app role can neither create a table nor disable RLS; tests stop before emptying a non-test DB | `scripts/crm-db`, `migrations/`, `alembic.ini`, `crm/testing.py:374-418` | `tests/crm/test_database.py:145-187` | **PASS** | **Verified**: `scripts/crm-db create`, fresh `alembic upgrade head`, and `downgrade base`/`upgrade head` twice. `crm_app` cannot `SET ROLE` to `crm_owner` or `crm_definer`. Not verified on PostgreSQL 18 (P1-017). |
| 1.3 Workspace isolation | With two workspaces, plain SQL as the app role sees only the current workspace's rows, and writing for the other fails | `platform/migration.py`, `db.py:235-239`, `migrations/versions/0001_foundation.py` | `test_database.py:190-264` | **PARTIAL** | RLS enabled, forced and with `USING`/`WITH CHECK` on `tenants` and on the 8 tables with a `tenant_id` (every one except `sessions`): **verified**. But the app role reads other workspaces' job rows through `crm_lease_jobs`, and all users and sessions directly (P1-004). There is no helper for composite foreign keys (P1-015). |
| 1.4 Request conventions | Repeat creates no second row and returns first response; stale revision returns `STALE_REVISION` with current; misspelled filter returns 422 | `platform/errors.py`, `idempotency.py`, `pagination.py`, `context.py`, `api.py:309-325` | `tests/crm/test_conventions.py` (9 pass) | **PARTIAL** | All three done-when checks pass. A concurrent repeat waits and is replayed rather than "told to retry" (P1-009). The whole request body is read into memory before any limit applies (P1-007). |
| 1.5 Sign-in, members, roles | Sign in and out; password change ends other sessions; last admin cannot be removed | `identity/` (routes, sessions, passwords, workspaces), `seed.py` | `test_identity.py` (13 pass), `test_seed.py` (2 pass) | **FAIL** | Cross-workspace account takeover (P1-001, CRITICAL). The last-admin guard is bypassed by two concurrent demotions, which leave zero admins (P1-005). The done-when tests themselves pass. |
| 1.6 Audit and event history | Every write so far produces exactly one audit row; the route-table test covers every route | `platform/history.py`, `context.py:157-185, 272-277` | `test_routes.py` (4 pass) | **PARTIAL** | Audit in the same transaction and the wrapper's check: **verified**. The route-table test does not check *roles* per route, as the plan requires (P1-010). The audit test covers only signed-in writes. |
| 1.7 Background jobs | Two workers never take the same job; a dead worker's job runs again after its lease; a job from a rolled-back transaction never runs | `platform/jobs.py`, `worker.py`, migration `crm_lease_jobs`/`crm_fail_exhausted_jobs` | `test_jobs.py` (6 pass) | **PARTIAL** | Done-when checks pass. The real worker woke on `NOTIFY` and processed a job across processes: **verified**. There is no lease fencing or renewal: a batch of 20 jobs is leased under one 60 s lease and run in sequence (P1-006). |
| 1.8 Files | A file from one workspace cannot be fetched from another; an expired link is refused | `platform/files.py` | `test_files.py` (6 pass) | **PARTIAL** | Isolation, expiry, tampering and file permissions: **verified**. Downloading a file whose name has non-Latin characters crashes with a 500 (P1-008). The size limit applies only after the whole body has been read (P1-007). An upload is written to disk before the transaction commits (P1-012). |
| 1.9 Live stream | A change by a session or the job worker reaches another session within a second; a reconnect replays what it missed | `platform/stream.py`, `api.py:285-301` | `test_stream.py` (6 pass) | **FAIL** | Done-when tests pass, and cross-process delivery through the real API was **verified**. But events committed out of order are dropped from live delivery (P1-002), and streams outlive revoked sessions (P1-003). |
| **Phase 1 checkpoint** | The isolation test passes across every table and route, and jobs and the stream work across processes | — | — | **FAIL** | P1-001 crosses workspaces through routes. P1-004 crosses them at the SQL level. Cross-process jobs and stream work (verified), apart from P1-002. |

---

## 3. Severity summary

| Severity | Count | IDs |
|---|---|---|
| CRITICAL | 1 | P1-001 |
| HIGH | 3 | P1-002, P1-003, P1-004 |
| MEDIUM | 4 | P1-005, P1-006, P1-007, P1-008 |
| LOW | 8 | P1-009 to P1-016 |
| INFO | 6 | P1-017 to P1-022 |

---

## 4. Findings

### CRITICAL

#### P1-001: An admin of one workspace can take over a member of another workspace

- **Severity:** CRITICAL (authentication and isolation across workspaces)
- **Affected requirement:** 1.5 (sign-in, one-time links); Phase 1 checkpoint ("neither can read the other's rows through any route", `crm-backend.md:350`); `crm-api.md:28` and `:34`
- **Description:** `users` is global, and a password belongs to the user rather than to a membership. Any workspace admin can create a password-reset link for anyone who has a membership in their workspace, including one that is only `invited`. They can create such a membership for any existing email by inviting it. Confirming the reset sets the user's single global password and revokes all their sessions in every workspace. The attacker then signs in to the victim's other workspace by naming its slug.
- **Evidence (Verified, probe `test_P1_001…`, §Appendix A):**
  1. `POST /v1/users` by admin A, for the email of workspace B's salesperson, returns 201. `find_or_create_user` returns the existing global user (`src/crm/identity/workspaces.py:226-243`; `src/crm/identity/routes.py:361-395`). The response also carries the victim's name as recorded elsewhere, not the name admin A typed, which is a further small leak across workspaces.
  2. `POST /v1/users/{id}/password-reset` returns 201. Only `removed` memberships are refused, so `invited` passes (`routes.py:451-461`, check at `:455`).
  3. `POST /v1/auth/password-reset/confirm` overwrites `users.password_hash` and revokes every session (`routes.py:288-298`; `sessions.py:71-85` with no `tenant_id`).
  4. `POST /v1/auth/login` with `"workspace": "beta"` returns 200 for workspace B (`routes.py:179-217`).
- **Impact:** Full account takeover across workspaces, giving the attacker everything the victim may see and do in B. It also locks the victim out. The pilot seed puts the same admin in both workspaces (`src/crm/seed.py:258-291`), so this is reachable today. It becomes much more serious once real tenants exist.
- **Recommended correction:** This needs a product decision, recorded as OPEN in the decision log (D-032). Options:
  - Never let a workspace admin set or reset credentials for a user who has an active membership in any other workspace. That user resets their own password by email, or through a platform-level operator.
  - Refuse reset links for `invited` memberships. The invitation is the only credential path for them.
  - Stop revealing the existing global name in the invite response.
- **Regression test:** The probe in Appendix A, moved into `tests/crm/test_identity.py`, should assert that step 2 or step 4 is refused. Add a variant in which B's member is an admin.

### HIGH

#### P1-002: The live stream drops events whose transactions commit out of position order

- **Severity:** HIGH (reliability and correctness of 1.9)
- **Affected requirement:** 1.9; `crm-api.md:89-95`; `crm-ui.md:40` ("A screen changes when a record … arrives on the stream, and at no other time")
- **Description:** `events.position` is an identity value assigned at `INSERT` (`history.py:81-101`), but `NOTIFY` is delivered at `COMMIT`. When transaction T1 takes position *p* and then commits after T2, which took *p+1*, the stream sends *p+1*, sets `sent = p+1`, and then discards *p* (`stream.py:463-465`). Replay uses the same position cursor (`stream.py:384-402`), so a reconnect cannot recover it either. The build plan's status note (`crm-build-plan.md:181`) says "Live delivery is unaffected; the window is a few milliseconds". The probe shows live delivery *is* affected. The window is the whole time between the event insert and the commit, which for job handlers (`jobs.py:389-397`) can be long.
- **Evidence (Verified, probe `test_P1_002…`):** A slow transaction emits `t.early`, a fast one emits `t.late` and commits, then the slow one commits. The stream delivered `['event: t.late']` only.
- **Impact:** A screen silently misses a change, and the client has no signal to resync. The risk grows with concurrency (the API, the worker and several users at once), which is exactly the Phase 1 checkpoint scenario.
- **Recommended correction (Recommendation):** Stop using "highest position seen" as the delivery high-water mark. Options:
  - Deliver every live notification and de-duplicate by a bounded set of positions already sent.
  - For replay, only treat positions below a safe horizon as final (for example the oldest in-progress transaction via `pg_snapshot_xmin(pg_current_snapshot())` with an `xid8` column), or re-scan a short trailing window on reconnect.
  - Correct the build-plan statement through a reviewed change. This review does not edit it.
- **Regression test:** The probe in Appendix A, plus a replay variant that reconnects with `Last-Event-ID = p+1` after the late commit and asserts that *p* is delivered.

#### P1-003: Streams outlive the session and the membership that opened them

- **Severity:** HIGH (authorization)
- **Affected requirement:** 1.5 (removal "ends their sessions here", `crm-api.md:143`); 1.9 ("a user receives only what their role may read", `crm-api.md:95`)
- **Description:** The stream route authenticates once, in a short transaction, and keeps `tenant_id` and `roles` for the rest of the stream's life (`context.py:254-259`, `stream.py:470-478`). `events_for` checks only `is_disconnected` (`stream.py:454-465`). Neither revoking the session, nor removing the membership, nor changing roles affects an open stream.
- **Evidence (Verified, probe `test_P1_008…`, raw ASGI stream):** After the admin removed the salesperson, `GET /v1/me` returned 401 for that session, but the open stream went on delivering `membership.updated` and the later `tenant.updated` with the new workspace name.
- **Impact:** A removed employee keeps a live feed of workspace records. From Phase 2 onwards that includes contacts, leads and messages, and it lasts for as long as the browser stays connected. A demoted user keeps the visibility of their old roles once Phase 2 narrows `visible()`.
- **Recommended correction:** Re-validate the session (revoked, expired or idle, active membership, current roles) at each keepalive and on `membership.updated` events for the subscriber's user, and close the stream when it fails. Cap a stream's lifetime at the idle limit.
- **Regression test:** The probe in Appendix A: assert that the stream ends, with no further `id:` lines, within one keepalive after removal or after `POST /auth/logout`.

#### P1-004: The application role can read identity data and jobs across workspaces

- **Severity:** HIGH (isolation at the database level; not reachable through any HTTP route found, but it removes the defence in depth that RLS is meant to provide)
- **Affected requirement:** 1.3 done-when ("plain SQL as the application role sees only the current workspace's rows"); `crm-backend.md:67`; `contracts.md:5`
- **Description:**
  - `users` (with `password_hash`) and `sessions` have no RLS, and `crm_app` holds `SELECT, INSERT, UPDATE` on both (migration `0001_foundation.py:143-155, 179-195`; grants verified through `information_schema.role_table_grants`). The app role can read every password hash and session, and can insert a valid session row for any user in any workspace.
  - `crm_lease_jobs` is `SECURITY DEFINER` (bypassing RLS) and executable by `crm_app` (`0001_foundation.py:81-102, 352-356`). It ignores `app.tenant_id` and returns, and leases, other workspaces' jobs and their payloads.
  - `crm_login_memberships(uuid)` returns the workspaces and roles of any user id (`0001_foundation.py:60-67`).
  - The API and the worker use the same role (`settings.py:120`; `worker.py:465`), so the leasing capability the worker needs is also available to the API process.

  The exemption for `users` and `sessions` and the five definer functions are documented choices (`crm-schema.md:12-13`, `crm-build-plan.md:176`). The build plan records them as not yet reviewed by a person.
- **Evidence (Verified, probe `test_P1_004…`):** As `crm_app` with no workspace set: `select count(password_hash) from users` returned 6 of 6, across both workspaces, and `sessions` spanned 2 workspaces. With `app.tenant_id` set to workspace B, `select … from crm_lease_jobs(...)` returned workspace A's job with payload `{"phone": "+919876543210"}`.
- **Impact:** Any SQL injection or query bug in the API becomes a breach of every workspace: password hashes, forged sessions, and job payloads, which will carry phone numbers and message content in Phases 3 and 4. RLS was meant to make such a bug harmless.
- **Recommended correction (PROPOSED, D-033):**
  - Give the worker its own role and grant the lease and fail functions only to it.
  - Make session lookup a definer function keyed by token hash, and revoke direct `SELECT` and `INSERT` on `sessions` from `crm_app`.
  - Restrict `users` to column privileges, with password hashes reachable only through a verify function.
  - Have `crm_login_memberships` take credentials, or a session, rather than any user id.
- **Regression test:** As `crm_app`, assert `has_table_privilege('crm_app','sessions','SELECT')` is false; `crm_lease_jobs` is not executable by the API role; no column of `users` other than the safe ones is selectable.

### MEDIUM

#### P1-005: Two concurrent demotions can leave a workspace with no admin

- **Severity:** MEDIUM (data integrity; recovery needs database access)
- **Affected requirement:** 1.5 ("the last admin cannot be removed")
- **Evidence (Verified, probe `test_P1_003…`):** With two admins, each demoted the other at the same time. Both got `200`, and 0 active admins were left. The check counts the other admins without a lock under `READ COMMITTED` (`routes.py:421-440`).
- **Impact:** Nobody can manage the workspace again (members, settings, later the approve-everything switch) without the database owner.
- **Recommended correction:** Lock the workspace's active admin memberships (`SELECT … FOR UPDATE`), or the `tenants` row, before counting. Or enforce the rule with a deferred constraint trigger.
- **Regression test:** The probe in Appendix A, asserting that exactly one request succeeds.

#### P1-006: Job leases have no fencing or renewal, and batches can run past their lease

- **Severity:** MEDIUM now (Phase 1 registers no job handlers); it must be fixed before Phase 3 or 4 side effects run as jobs
- **Affected requirement:** 1.7; `contracts.md:26` ("lease/fencing token") and `:74` ("Use lease fencing so expired workers cannot dispatch")
- **Description (Inspection):** `run_pending` leases up to 20 jobs under one lease of `worker_lease_s`, default 60 s, then runs them one after another (`jobs.py:358-380`). It does not check before starting that the lease is still held, and it never renews it (`jobs.py:383-401`). Once the lease expires, another worker leases the same job (`0001_foundation.py:91`), and both run it. The loser's database writes are rolled back by the `leased_by` check at `jobs.py:393-400`, but anything it did outside the database (a LiveKit dispatch, a WhatsApp send) has already happened. Handlers receive no fencing token.
- **Impact:** Messages or call dispatches would be duplicated under load or with slow handlers, which is the failure `contracts.md` calls out.
- **Recommended correction:** Lease one job at a time, or re-check and extend the lease before each job. Add lease renewal while a handler runs. Pass the attempt number as a fencing token, which providers and later ledgers can compare.
- **Regression test:** Set the lease to 1 s and lease two jobs. The first handler sleeps 2 s. A second worker leases job 2. Assert that job 2's handler is entered only once.

#### P1-007: Request bodies are read in full before any size limit

- **Severity:** MEDIUM (denial of service by an authenticated user; the 1.8 size limits are applied only after the fact)
- **Affected requirement:** 1.8 ("size and type limits"); 1.4
- **Description (Inspection):**
  - Every signed-in write calls `idempotency.begin`, which calls `await request.body()` and holds the whole body in memory to hash it (`idempotency.py:134-141`, called from `context.py:268-269`).
  - For `POST /files`, Starlette's multipart parser has already spooled the whole upload before the handler's 25 MB check runs (`files.py:149-153`).
  - No limit on body size is configured at the server or in middleware (`api.py:309-325`).
- **Impact:** Any signed-in member can exhaust the process's memory or disk with one large request.
- **Recommended correction:** Add an ASGI middleware that rejects a `Content-Length` over the route's limit and counts streamed bytes. Hash the body while streaming it, after the limit check.
- **Regression test:** A 30 MB `POST /v1/files` and a 5 MB JSON `POST /v1/users` are refused with 413 or 422 without being buffered.

#### P1-008: Downloading a file whose name has non-Latin characters crashes

- **Severity:** MEDIUM (functional: the pilot is in India, and Hindi file names are likely)
- **Affected requirement:** 1.8
- **Evidence (Verified, probe `test_P1_005…`):** Uploading `ब्रोशर.pdf` returned 201. `GET` on its signed link raised `UnicodeEncodeError: 'latin-1' codec can't encode character 'ब'`, which a server returns as a 500. `safe_name` keeps Unicode word characters (`files.py:135-137`), and the name is put raw into `Content-Disposition` (`files.py:236`).
- **Impact:** Such files are stored but can never be downloaded.
- **Recommended correction:** Send `Content-Disposition` with an ASCII fallback `filename=` and an RFC 5987 `filename*=UTF-8''…`.
- **Regression test:** The probe, asserting 200 and a correctly decoded `filename*`.

### LOW

#### P1-009: A concurrent idempotent repeat waits instead of being told to retry
- **Affected requirement:** 1.4 ("a repeat that arrives while the first is still running is told to retry")
- **Evidence (Verified, probe `test_P1_006…`):** Two simultaneous identical `POST /v1/users` requests with the same key both returned 201, the second with `Idempotent-Replay: true`. The second waited on the unique index until the first committed. The `IDEMPOTENCY_CONFLICT` "still running" branch (`idempotency.py:195-201`) is in effect unreachable, as the module docstring admits (`idempotency.py:3-5`). A route that *returned*, rather than raised, a 4xx would also leave its key with `completed_at` null for 24 h (`context.py:272-277`). No Phase 1 route does this.
- **Impact:** The behaviour differs from the spec. A slow first request holds a pooled connection for every waiting repeat.
- **Correction:** Either record the key in a short separate transaction, or use `lock_timeout` and `NOWAIT`, and answer `IDEMPOTENCY_CONFLICT` with `retryable: true`. Or have the spec owner accept "wait and replay" (OPEN, D-038).
- **Test:** Two concurrent requests where the first is slowed. Assert that the second is answered 409 with `retryable` within 1 s.

#### P1-010: The route-table test does not check roles per route
- **Affected requirement:** 1.6, and the plan's working rule (`crm-build-plan.md:41`): "checks sign-in, role and the answer for another workspace's record"
- **Evidence (Inspection):** `test_routes.py:47-49` checks only that an `@access` declaration exists. Roles are exercised for three routes only (`test_identity.py:313-321`). The audit-row test (`test_routes.py:95-144`) covers signed-in writes only. Public writes are untested, and `POST /auth/invitations/accept` writes two audit rows (`routes.py:264`, `:166`).
- **Correction:** A table of the expected group for every route, taken from `crm-api.md` §Endpoints, asserting 403 for the next lower role.

#### P1-011: Sign-in and one-time-link routes have no throttling
- **Evidence (Inspection):** `routes.py:179-217, 237-298`. No limit on attempts per account or per IP. Rate limits are scheduled for Phase 7 (`crm-build-plan.md:415`, `crm-api.md:523`).
- **Correction:** Track this for the pilot. Argon2id slows guessing but does not stop it.

#### P1-012: An upload is written to storage before its transaction commits
- **Evidence (Inspection):** `files.py:171-175`: `storage.put` runs before the audit insert and the commit. A later failure leaves an orphaned file with no reconciliation. A missing file is answered with `NOT_FOUND` (`files.py:228-231`), which is correct.
- **Correction:** Write to a staging key, or sweep orphans with a job.

#### P1-013: `CRM_PASSWORD_HASHING=fast` is accepted outside tests
- **Evidence (Inspection):** `settings.py:134-135`, `passwords.py:113-117`: weak Argon2 parameters can be chosen from the environment with no guard.
- **Correction:** Refuse `fast` unless an explicit test profile is set. This ties in with Phase 7's profile check (`crm-build-plan.md:418`).

#### P1-014: The signed download token sits in the query string
- **Evidence (Inspection):** `files.py:215`. Uvicorn's access log records the path with its query, so a valid 5-minute bearer link can land in logs. This was inferred from Uvicorn's default behaviour and not executed.
- **Correction:** Strip the query from access logs, or exchange the link for a short cookie.

#### P1-015: There is no helper for composite foreign keys, and references to users are not tied to the workspace
- **Affected requirement:** 1.3 ("foreign keys that include it"); `contracts.md:5`; `crm-schema.md:8`
- **Evidence (Inspection):** `migration.py:41-44` adds `uq_<table>_tenant_id_id` but offers no composite foreign key helper. `files.created_by`, `user_tokens.user_id` and `api_tokens.created_by` reference global `users` with nothing to require a membership in the row's workspace (`0001_foundation.py:208-210, 225, 347`). Phase 1 has no reference from one workspace table to another, so the foreign-key part of the requirement is not yet exercised.
- **Correction:** Add the helper before Phase 2, which introduces many such references, and a test that every foreign key between workspace tables includes `tenant_id`.

#### P1-016: The stream's message shape differs from the API spec
- **Evidence (Inspection):** `crm-api.md:93` says `id` is the events row id and `data` is "the full updated record". The implementation sends `id: <position>` and `data: {event_id, occurred_at, source, record, payload}` (`stream.py:302-336`). Positions are global across workspaces, so a client can see roughly how active other workspaces are.
- **Correction:** Decide which is authoritative (OPEN, D-037) and update the spec or the code. Consider positions per workspace.

### INFO

- **P1-017. PostgreSQL version.** The build plan specifies PostgreSQL 18 (`crm-build-plan.md:19`), `crm-backend.md:63` and the README say 17 or newer, and this review ran on **16.15**. These do not conflict, but nothing was verified on the target version.
- **P1-018. Spec conflict on append-only "apart from" tables.** `crm-schema.md:10` says such tables have a trigger. `crm-build-plan.md:121` allows grants *or* a trigger. The helper uses column-level grants (`migration.py:23-27`). No Phase 1 table is affected. Until the spec owner decides, `crm-schema.md` appears authoritative for the mechanism.
- **P1-019. A voice test fails, and not because of the CRM.** `tests/test_tts_server.py::test_client_disconnect_stops_synthesis` fails three times out of three in this environment, both at the reviewed commit and at its parent `44430d8` (run in a temporary worktree). So the claim that "the whole suite passes" is not reproduced here. It is likely specific to the environment and needs checking on the developer's Mac.
- **P1-020. Task 1.1 deviations.** The module packages (catalog, crm, conversations, …) were deferred, and the worker moved to 1.7. This is documented at `crm-build-plan.md:106` and consistent with `AGENTS.md`. Phase 1 registers no job handlers (`worker.py` imports none), so "a change made by the job worker reaches the stream" can only be shown with handlers the tests register. That was done in process (`test_stream.py:172-181`), and across processes only with a job that fails because it has no handler (§5).
- **P1-021. Test helpers ship in the production package.** `src/crm/testing.py`, including table truncation, is part of the installed package. The two-step database-name guard (`testing.py:374-382`) mitigates this, and it was verified by test.
- **P1-022. Unique indexes are not all scoped by workspace.** `crm-backend.md:67` and `crm-schema.md:8` say unique indexes are scoped by workspace, but `token_hash`, `events.position` and `tenants.slug` are global. This is reasonable for global lookups, but it should be written down as an exception.

### Spec conflicts identified

| Topic | Documents | Which appears authoritative |
|---|---|---|
| Live-delivery effect of commit ordering | `crm-build-plan.md:181` vs observed behaviour (P1-002) | Observed behaviour. The plan's statement is wrong. |
| Stream message `id` and `data` | `crm-api.md:93` vs `stream.py`, `crm-schema.md:571` (`position`) | Unresolved (D-037) |
| Append-only mechanism | `crm-schema.md:10` vs `crm-build-plan.md:121` | `crm-schema.md` (P1-018) |
| Concurrent idempotent repeat | `crm-build-plan.md:128` vs `idempotency.py:3-5` | Build plan, until amended (D-038) |
| PostgreSQL version | `crm-build-plan.md:19` (18) vs `crm-backend.md:63`, README (17+) | Compatible. Build plan for the pilot. |
| Command and API names | `contracts.md:32-` (`POST /sessions`, …) vs `crm-api.md` | `crm-api.md`. `contracts.md` calls its names "proposed … not existing endpoints". |

---

## 5. Tests executed

Environment: Linux cloud container; Python 3.13.18; PostgreSQL **16.15**, a throwaway cluster started for this review; dependencies from `requirements.lock` plus `pytest==9.1.1`, `pytest-asyncio==1.4.0` and `ruff==0.16.9` from `requirements-dev.in`, installed into a virtualenv outside the repository. The repository's `.venv` does not exist here, so commands used that virtualenv's binaries rather than `.venv/bin/...`. "`$VENV`" below is that virtualenv.

| # | Command | Result |
|---|---|---|
| 1 | `PGHOST=localhost PGSUPERUSER=postgres scripts/crm-db create` | `database crm ready`, `database crm_test ready` |
| 2 | `CRM_MIGRATION_DATABASE_URL=postgresql://crm_owner@localhost/crm $VENV/bin/alembic upgrade head` (fresh DB) | exit 0; `scripts/crm-db status` → `crm: 0001` |
| 3 | `alembic downgrade base`, then `upgrade head`, run twice | Both cycles succeed. After `downgrade` only `alembic_version` remains and no `crm_*` function. |
| 4 | `$VENV/bin/ruff check .` / `$VENV/bin/ruff format --check .` | `All checks passed!` / `109 files already formatted` |
| 5 | `$VENV/bin/python -m pytest -q -p no:cacheprovider` (whole suite) | **1 failed, 235 passed, 1 skipped, 13 xfailed**. The failure is `tests/test_tts_server.py::test_client_disconnect_stops_synthesis` (P1-019). The skip is `test_app.py:94`, with no server on the default socket. The 13 xfails are the journey steps, each stopping at `POST /v1/projects` (Phase 2) as intended. |
| 6 | `$VENV/bin/python -m pytest -q tests/crm -rs` | **72 passed, 1 skipped, 13 xfailed** |
| 7 | `PGHOST=localhost PGUSER=postgres $VENV/bin/python -m pytest -q tests/crm/test_app.py` | **6 passed**: the skipped health check passes when pointed at the server |
| 8 | `pytest tests/test_tts_server.py`, three times at HEAD; once at `HEAD~1` in a temporary `git worktree` (removed afterwards) | `1 failed, 4 passed` every time, so the failure is pre-existing |
| 9 | Review probes (Appendix A), run from outside the repository against the repository's own fixtures: `pytest -s --rootdir=<scratch>/probe <scratch>/probe/test_probes.py <scratch>/probe/test_stream_revocation.py` | 8 probes, each confirming its finding: P1-001 takeover succeeded; P1-002 only `t.late` delivered; P1-005 `RACE 200 200`, `ADMINS_LEFT 0`; P1-004 `USERS (6, 6) SESSION_TENANTS 2`, B leased A's job; P1-008 `UnicodeEncodeError`; P1-009 `201 201`, second replayed; reset link for an invited-only member `201`; P1-003 stream delivered `membership.updated` and `tenant.updated` after removal |
| 10 | `python -m crm.seed`, twice, against the dev DB | First run: `ats-homekraft: created with 2 member(s)`, `synthetic-isolation: created with 1 member(s)`. Second run: `already there` for both. |
| 11 | `env -i … python -m crm.worker` with no settings | exit 1: `CRM settings missing or invalid: CRM_DATABASE_URL, CRM_SIGNING_KEY (at least 32 characters)` |
| 12 | Real `python -m crm.api` and `python -m crm.worker` processes; `curl` login and `curl -N /v1/stream`; a third process appends an event and enqueues a job | The stream received `id: 1 / event: review.cross_process`. The worker woke on `NOTIFY` and failed the job terminally (`LookupError: no handler…`, `max_attempts=1`). Health returned `{"ok":true,"database":"reachable"}`. |
| 13 | `psql` as `crm_app`: `set role crm_definer` / `crm_owner`; an invalid `app.tenant_id`; RLS flags; grants | Both `SET ROLE`s denied. Invalid UUID → error, fail closed. `relforcerowsecurity` is true on tenants, jobs and files and false on users and sessions. Grants as listed in P1-004. |

All review processes were stopped. The probe files, the virtualenv, the database cluster and uploaded files were all kept outside the repository and are not committed.

## 6. Tests not executed

| What | Why |
|---|---|
| Anything on PostgreSQL 18 or macOS/Homebrew, the specified target | Not available. Ran on PostgreSQL 16.15 on Linux (P1-017). |
| `scripts/crm-db migrate`, `scripts/run-crm-api`, `scripts/run-crm-worker` as written | They call `.venv/bin/...`, which does not exist in this container. The same modules were run directly with the review virtualenv instead. |
| A real browser: `Secure` cookie on `http://localhost`, `EventSource` reconnect and back-off | No browser session with the web app, which is not built yet (no screens before Phase 4) |
| A job handler with external side effects running twice (P1-006) | No Phase 1 handler exists. The finding rests on inspection. |
| An oversized body exhausting memory (P1-007) | Not run, to avoid destabilising the container. Rests on inspection. |
| Whether Uvicorn's access log records the file token (P1-014) | Inferred from Uvicorn's defaults, not observed |
| Load, soak and failover (database restart while the stream listens; the listener reconnecting) | Out of scope for this review's time. The reconnect loop in `stream.py:405-420` and `worker.py:452-460` was inspected only. |
| The browser voice harness | Unrelated to Phase 1 CRM. Only the existing pytest voice tests ran (#5). |

---

## 7. Security and multi-tenant isolation assessment

**What holds (Verified):**
- RLS is enabled, forced, and has `USING` and `WITH CHECK` on `tenants`, `memberships`, `api_tokens`, `user_tokens`, `audit_events`, `events`, `jobs`, `idempotency_keys` and `files` (`migration.py:32-38`; test at `test_database.py:190-215`; `psql`).
- `crm_app` is `NOBYPASSRLS`, owns nothing, cannot create tables, disable RLS, truncate, or assume `crm_owner` or `crm_definer`.
- A missing workspace setting yields no rows, since `crm_current_tenant()` returns null (`0001_foundation.py:123-126`). A malformed one raises an error.
- The setting is local to the transaction (`set_config(..., true)`, `db.py:235-239`), so it cannot leak through pooled connections. Each request runs in one transaction (`context.py:261-277`). Jobs run in their own workspace (`jobs.py:389-391`).
- Another workspace's record answers 404 on every route that takes a path parameter (`test_routes.py:63-83`). Writing a row for another workspace fails (`test_database.py:259-264`).
- File links are HMAC-signed over the workspace, the file and the expiry, compared in constant time, and expire after 5 minutes. A link for one file does not open another. Storage paths are confined to the root (`files.py:102-106, 178-205`).
- Stream fan-out is grouped by workspace and loads events under that workspace's RLS (`stream.py:357-382`). A forged `NOTIFY` cannot cross workspaces, because the event is re-read under the named workspace's policy.
- Passwords use Argon2id with library defaults, hashed in a thread. Unknown emails are checked against a dummy hash for even timing (`passwords.py`). Cookies are `HttpOnly; Secure; SameSite=Lax`, and only a SHA-256 of the session token is stored. Writes under `/v1/` need an exact `Origin`, including sign-in (`api.py:313-321`). Sessions expire when idle and at a maximum age, and both were tested.

**What does not hold:**
- Accounts can be taken over across workspaces through a route (P1-001, CRITICAL).
- Open streams ignore session revocation and membership changes (P1-003, HIGH).
- The application role sees across workspaces at the SQL level: users, sessions, jobs and memberships (P1-004, HIGH).
- References to global `users` are not tied to the workspace (P1-015, LOW).

**Service-to-service authentication:** not applicable to Phase 1. The voice worker's routes, its tokens for one conversation and its service secret arrive in Phase 3 (`crm-build-plan.md:252, 259`). One design note: `CRM_SIGNING_KEY` currently signs file links. If Phase 3 signs conversation tokens with the same key, the claims must be separated by purpose, or the keys kept distinct (OPEN, D-035).

**Overall:** isolation within a workspace is well enforced by the database. Isolation of identities across workspaces is not.

## 8. Database and migration assessment

- **A fresh database initialises, and migrations repeat:** verified (§5 #1 to #3). There is a single revision, `0001`, with no ordering concerns yet. `env.py` refuses offline mode and runs as the owner.
- **The schema matches the models:** `test_database.py:145-157` compares the Alembic metadata, and it passes. Phase 1's 11 tables match `crm-build-plan.md:443`.
- **Constraints:** check constraints on statuses, roles, purposes and actor types; unique indexes on email (citext), slug, token hashes and `(tenant_id, user_id)`; a partial unique index for pending job dedupe keys; a partial index on due jobs. `(tenant_id, id)` is unique on every workspace table.
- **Gaps:**
  - No composite foreign keys yet (P1-015).
  - `events.contact_id`, `opportunity_id` and `conversation_id` have no foreign keys. This is intended: they are added in later phases (`crm-build-plan.md:44`).
  - There is no retention index or sweep for `idempotency_keys.expires_at`; expired keys are only overwritten when reused (`idempotency.py:180-192`). LOW, for Phase 7 retention.
- **Transaction boundaries:** one per request, and the audit, event, `NOTIFY` and job are all in it (`history.py`, `jobs.py:318-351`). A rolled-back job never runs (verified). The exception is the file storage write, which precedes the commit (P1-012).
- **Roles:** `crm_owner` for migrations, `crm_app` for runtime, and `crm_definer` with `NOLOGIN BYPASSRLS` owning the definer functions with a pinned `search_path`. The connections the API and worker use are `crm_app` (`.env.example:398`, `testing.py:350`). The worker does not have a role of its own (P1-004).
- **Append-only:** `audit_events` and `events` have only `SELECT, INSERT` for `crm_app` (verified, and by test `test_database.py:228-248`). The test parses the schema document for tables marked append-only.

## 9. API and architecture assessment

- The structure follows `crm-backend.md:39`: one FastAPI modular monolith, a separate worker, PostgreSQL, no broker. Routes are versioned under `/v1`, and `/health` sits outside. Every route must declare its access or start-up fails (`context.py:231-233`).
- Errors use the shape `{code, message, retryable, request_id, current_revision?, details?}`, consistent with `crm-api.md:66`, including for validation errors (`errors.py:354-382`). The request id is echoed and validated by a regex (`api.py:272, 311-312`).
- Unknown query parameters are refused, and cursor pagination is opaque (`context.py:237-244`; `pagination.py`).
- Settings fail closed (`settings.py:141-175`). HTTPS is required for a remote web origin. The test settings never read `.env` (`testing.py:355-367`).
- Responsibilities are separated: routes in `identity/routes.py` and `platform/files.py`; cross-cutting concerns in `platform/context.py`; infrastructure in `db.py` and `platform/jobs.py`, `stream.py`. Domain rules such as last-admin and settings validation sit in the routes, which is acceptable at this size.
- Logging is minimal and avoids secrets. Job errors log the exception message, truncated to 2,000 characters (`jobs.py:406-407`), which may later carry provider payloads. LOW, for awareness.
- Deviations from the spec are listed in §4, *Spec conflicts identified*.

**Architectural questions** (recorded in the [decision log](../decision-log.md), not resolved here):

1. **Node.js vs Python.** No document in the repository describes a Node.js CRM backend. `architecture.md:7` proposes Python for the API; `crm-backend.md:39, 63` specify FastAPI and SQLAlchemy; the build plan's decisions of 2026-10-17 put the code in `src/crm/` on the shared Python environment (`crm-build-plan.md:19-21`). Node appears only in the front-end tooling (`README.md:39`) and in the reference systems that were audited (`realestate-voice-agent-audit.md:40`). Within the repository, Python is the specified choice. Whether it supersedes an earlier Node.js direction outside the repository needs the decision-maker's confirmation (D-030). **Phase 1 impact:** the whole implementation is Python. A reversal would discard Phase 1.
2. **Smartflo.** `crm-backend.md:35` leaves telephony for later, and the build plan scopes browser calls only (`crm-build-plan.md:9`). The reference audit recommends *replacing* Tata Smartflo click-to-call with a SIP trunk through LiveKit SIP (`realestate-voice-agent-audit.md:140, 188`). That conflicts with Smartflo as the provider. The specified boundary is independent of transport: the worker talks to `/internal/v1/conversations/{id}/…` (`crm-api.md:443-489`), and `architecture.md:37` requires audio normalised at the transport boundary. Telephony webhooks are planned under `/webhooks/...` (`crm-backend.md:58`). **Phase 1 impact:** none. Nothing about telephony is built (D-031).
3. **Tenant model.** Global users with memberships in each workspace, a workspace chosen at sign-in, and settings JSON with a strict schema (`workspaces.py:178-188`). Integrations for a single workspace (channel accounts) arrive in Phase 4. P1-001 shows that the global-user model needs an explicit rule for who may manage credentials of a person in several workspaces, before more workspaces exist (D-032).
4. **Voice-worker credential isolation.** Not built in Phase 1. Risks to settle now: the shared signing key (D-035) and the shared database role (P1-004, D-033).
5. **Contracts for a separate voice runtime and MCP.** The `/internal/v1` worker API (bearer token, idempotent numbered batches, epochs) suits a separate Python process. MCP is planned at `/mcp` with OAuth (`crm-backend.md:59`). Note that the `/v1` origin check (`api.py:313-317`) refuses writes from any non-browser client, so MCP and tools must not reuse `/v1` with cookies. That matches the spec's separate surface. Proposed names in `contracts.md` differ from `crm-api.md` (D-036).

## 10. Reliability and operational assessment

- **Jobs:** the outbox in the same transaction, `SKIP LOCKED` leasing, exponential backoff (5 s to 1 h), a maximum number of attempts, failing jobs whose last lease expired, and dedupe keys. All tested. The real worker wakes on `NOTIFY` and also polls (`worker.py:463-491`). It handles SIGINT and SIGTERM, and a failing handler does not stop it. The risks are fencing and renewal (P1-006).
- **Stream:** one `LISTEN` connection per API process, reconnecting after 1 s. A full queue turns into `resync` (`stream.py:376-382, 455-457`). The `Last-Event-ID` replay limit is 500, beyond which the client gets `resync`. Risks: ordering (P1-002) and authorization lifetime (P1-003). Dispatch loads each event with a database query, one at a time on the listener task (`stream.py:413-417`), so a burst of events delays every stream in the process. Inspection only; unlikely to matter at pilot scale.
- **Restart recovery:** leases expire and jobs are re-leased (tested). Nothing on the stream is persisted, and clients replay from `events`.
- **Operational:** `/health` covers only the database; it does not report whether the stream listener is connected or whether the worker is alive. There are no metrics or tracing yet, which Phase 7 schedules. The README's CRM commands were checked against the scripts. They assume `.venv` and a Homebrew socket, and `PGHOST`/`PGSUPERUSER` were needed in this container.

## 11. Outstanding risks

1. Accounts can be taken over across workspaces until P1-001 is fixed. This becomes more serious as the second, synthetic workspace and any later real tenants are used.
2. Phase 2 will add contacts and leads to the stream. P1-002 and P1-003 then lose or leak customer data on screen.
3. Phases 3 and 4 add job handlers with external effects. P1-006 then duplicates sends or dispatches, and P1-004 widens what an API bug exposes.
4. Composite foreign keys (P1-015) must exist before Phase 2's 25 tables reference each other. Retrofitting them later costs more.
5. Nothing has been verified on PostgreSQL 18, the pilot target (P1-017).
6. The "whole suite passes" claim is not reproduced here (P1-019).

## 12. Recommended remediation, in priority order

These are recommendations. Each needs approval, and some need the product decisions recorded as OPEN.

1. **P1-001.** Decide the credential-management rule for people in several workspaces (D-032). Refuse admin-created reset links for users with active memberships elsewhere, and for invited-only memberships. Stop returning global names from invites. Add the takeover regression test.
2. **P1-003.** Re-validate stream sessions at each keepalive and on membership changes, and close revoked streams. Add a regression test.
3. **P1-002.** Redesign the stream's delivery and replay cursor so that events committing out of order are delivered. Correct the build-plan statement through a reviewed edit. Add live and replay regression tests.
4. **P1-004.** Separate the worker's role. Move session and user lookups behind definer functions and revoke direct access. Add privilege assertions to `test_database.py` (D-033).
5. **P1-005.** Lock before the last-admin check. Add a concurrency test.
6. **P1-015.** Add the composite foreign key helper and its test before any Phase 2 migration.
7. **P1-006.** Add lease fencing and renewal before any job handler with side effects (by Phase 3 at the latest).
8. **P1-007, P1-008.** Body-size middleware; RFC 5987 `Content-Disposition`.
9. **P1-010.** A role matrix in the route-table test.
10. **P1-009, P1-016.** Resolve the spec disagreements (D-037, D-038), then align the code or the spec.
11. **LOW and INFO.** P1-011 to P1-014 and P1-017 to P1-022 can be tracked as follow-up. Re-run the suite on PostgreSQL 18 on the developer's Mac and investigate P1-019 there.

## 13. Phase 1 exit recommendation

**PHASE 1 NOT APPROVED**

Evidence:
- One **CRITICAL** finding is unresolved and reproduced end to end: an account in another workspace can be taken over through public routes (P1-001). This breaks the Phase 1 checkpoint that no workspace can reach another's data through any route (`crm-build-plan.md:172`, `crm-backend.md:350`).
- Three **HIGH** findings are unresolved and reproduced: stream events lost when commits arrive out of order (P1-002), streams outliving revoked sessions (P1-003), and SQL-level reach across workspaces for the application role (P1-004). Under the review's rules, unresolved HIGH findings preclude approval.
- Tasks 1.5 and 1.9 are classed **FAIL**, and the checkpoint is **FAIL**.

The foundation is sound in most respects (§7 to §10), and the fixes are contained. Items 1 to 6 in §12 should be resolved and re-reviewed before Phase 2 starts. P1-006, P1-007 and P1-008 are MEDIUM and could be tracked as follow-up, provided P1-006 is fixed before the first job handler with external side effects, and P1-007 and P1-008 before the pilot handles real files. The LOW and INFO findings can safely be tracked as follow-up work.

---

## Appendix A: probe tests used as evidence

These were run from a scratch directory outside the repository, reusing the repository's fixtures (`tests/crm/conftest.py`) unchanged. They are kept here so the findings can be reproduced and turned into regression tests. In their current form they *assert the defect*, so each must be inverted when it is adopted.

```python
# conftest.py (scratch): load the repository's CRM fixtures under another module name
import importlib.util, sys
sys.path.insert(0, "<repo>/tests/crm")
_spec = importlib.util.spec_from_file_location("repo_crm_conftest", "<repo>/tests/crm/conftest.py")
_mod = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_mod)
clock, crm, a, b, login, anonymous = _mod.clock, _mod.crm, _mod.a, _mod.b, _mod.login, _mod.anonymous
```

```python
# test_probes.py (abridged to the assertions that establish each finding)
async def test_P1_001_admin_of_one_workspace_takes_over_member_of_another(a, b, crm, login):
    admin_a = await login(a, "admin")
    victim = b.people["sales"]
    invited = await admin_a.request("POST", "/v1/users",
        json={"email": victim.email, "name": "x", "roles": ["salesperson"]})
    assert invited.status_code == 201                      # reveals victim's global name too
    user_id = invited.json()["user"]["id"]
    reset = await admin_a.request("POST", f"/v1/users/{user_id}/password-reset")
    assert reset.status_code == 201                        # allowed for an 'invited' membership
    token = reset.json()["secret"]["password_reset"]["token"]
    assert (await Api(crm.app).request("POST", "/v1/auth/password-reset/confirm",
        json={"token": token, "password": "attacker chosen password"})).status_code == 200
    into_b = await Api(crm.app).request("POST", "/v1/auth/login",
        json={"email": victim.email, "password": "attacker chosen password", "workspace": "beta"})
    assert into_b.status_code == 200 and into_b.json()["workspace"]["slug"] == "beta"

async def test_P1_002_live_stream_drops_an_event_that_commits_out_of_order(crm, a):
    # subscribe via stream.events_for(...); slow txn appends t.early (position p) and stays open;
    # fast txn appends t.late (p+1) and commits; slow txn commits.
    ...
    assert "event: t.late" in got and "event: t.early" not in got

async def test_P1_003_concurrent_demotions_leave_no_admin(a, crm, login):
    # promote manager to admin; admin and manager demote each other via asyncio.gather
    ...  # observed: both 200, 0 active admins

async def test_P1_004_app_role_reads_every_workspaces_users_sessions_and_jobs(crm, a, b, login):
    # as crm_app: select count(password_hash) from users -> all; sessions span 2 workspaces;
    # with app.tenant_id = B: select ... from crm_lease_jobs('api', now(), 60, 10) -> A's job

async def test_P1_005_non_latin_filename_download(a, login, anonymous):
    # upload "ब्रोशर.pdf" -> 201; GET signed url -> UnicodeEncodeError (500)

async def test_P1_006_concurrent_repeat_waits_instead_of_retry(a, login):
    # two concurrent POST /v1/users with the same Idempotency-Key -> 201, 201 (second replayed)

async def test_P1_008_removed_member_keeps_receiving_stream(a, crm, login):
    # raw ASGI GET /v1/stream with the salesperson's cookie; admin removes them; /v1/me -> 401;
    # admin renames workspace; the open stream still delivers membership.updated, tenant.updated
```

In the probe file names, `test_P1_005` is this report's P1-008, `test_P1_006` is P1-009, `test_P1_003` is P1-005, and `test_P1_008` is P1-003. The probes were numbered before the findings were ranked by severity.
