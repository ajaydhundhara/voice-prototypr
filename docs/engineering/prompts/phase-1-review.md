# Prompt: Phase 1 Engineering Review — CRM Backend

Archived on 2026-11-05. This is the complete prompt given for the task, reproduced verbatim below the rule. The corresponding report is [reviews/phase-1-review.md](../reviews/phase-1-review.md).

---

# Task: Phase 1 Engineering Review — CRM Backend

You are working in the `voice-prototypr` repository on the `crm-backend` branch.

Your task is to conduct a thorough engineering review of Phase 1 of the CRM backend implementation.

This is a review and verification task, not a feature-development task. Do not begin Phase 2 implementation.

## 1. Objectives

Establish whether Phase 1 is genuinely complete, correctly implemented, secure, maintainable, and ready for Phase 2.

The repository's `docs/specs/crm-build-plan.md` is the primary reference for Phase 1 scope and acceptance criteria.

Read the actual repository documents and source code. Do not rely on summaries or assumptions.

Also inspect the relevant supporting specifications, including:

- `docs/specs/crm-backend.md`
- `docs/specs/crm-api.md`
- `docs/specs/crm-schema.md`
- `docs/specs/crm-ui.md`
- `docs/specs/contracts.md`, if present
- Relevant architecture and policy-plane specifications
- Existing tests, migrations, configuration and deployment files

If two specifications conflict, report the conflict and identify which document currently appears authoritative. Do not silently resolve it.

## 2. Verify the working state first

Before reviewing:

1. Confirm the current branch is `crm-backend`.
2. Record the current commit SHA and commit message.
3. Inspect `git status`.
4. Identify any uncommitted changes.
5. Do not discard, overwrite, reset or revert existing user changes.
6. Do not switch branches.

If the working tree contains unrelated changes, leave them untouched and clearly report them.

## 3. Review every Phase 1 task

Use the exact Phase 1 task breakdown in `docs/specs/crm-build-plan.md` (including tasks 1.1–1.9, where applicable).

For every task:

- Identify the intended requirement.
- Identify the source files and tests implementing it.
- Verify whether the implementation actually satisfies the requirement.
- Run relevant tests where practical.
- Identify missing, incomplete or incorrect behaviour.
- Identify security, reliability, data-integrity and maintainability concerns.
- Record evidence using repository paths and line numbers wherever possible.

Do not mark a requirement complete merely because a corresponding file or test exists.

## 4. Review these engineering concerns carefully

### A. Database and migrations

- Fresh database initialization.
- Migration ordering and repeatability.
- Schema consistency with the CRM specifications.
- Transaction boundaries.
- Constraints, indexes and foreign keys.
- PostgreSQL application roles and permissions.
- Whether application connections use the intended restricted role.
- Whether tenant isolation is enforced at the database level as specified.

### B. Multi-tenant isolation

Treat tenant isolation as a critical security requirement.

Inspect:

- Tenant/workspace ownership of records.
- PostgreSQL row-level security policies.
- Whether RLS is enabled and forced where required.
- Whether application roles can bypass RLS.
- Tenant context propagation.
- Behaviour when tenant context is missing or invalid.
- Cross-tenant reads, writes, updates and deletes.
- Background jobs and worker access.
- File access and signed download URLs.
- Event streams and replay.

Identify any route or code path that could expose another tenant's data.

Where practical, run explicit cross-tenant tests. Do not claim isolation is verified unless it has been tested using the actual application database role and realistic tenant contexts.

### C. Authentication and authorization

Review:

- Password handling.
- Session creation, storage, expiry and revocation.
- Cookie security.
- Authentication middleware.
- Role and permission checks.
- Workspace membership checks.
- Origin/CSRF protection for state-changing requests.
- Token signing and validation.
- Service-to-service authentication.

### D. Audit, events and live streaming

Review:

- Audit event creation.
- Domain event creation.
- Transactional consistency between data changes and events.
- Event ordering and replay.
- Duplicate event handling.
- Server-sent event delivery.
- Reconnection and cursor behaviour.
- Tenant and user authorization on streams.

### E. Background jobs and reliability

Review:

- Job creation and processing.
- Job claiming and leasing.
- Retry behaviour.
- Failure handling.
- Idempotency.
- Concurrent worker behaviour.
- Recovery after process restart.
- Transactional outbox implementation, if applicable.
- PostgreSQL notification and polling behaviour.

### F. Files and storage

Review:

- Upload validation.
- File size and content restrictions.
- Storage path isolation.
- Signed URL generation and expiry.
- Download authorization.
- Tenant isolation.
- Handling of missing or expired files.

### G. API and application structure

Review:

- API versioning and route organization.
- Request and response validation.
- Error response consistency.
- Settings and environment variable handling.
- Logging and sensitive-data exposure.
- Separation of API, domain and infrastructure responsibilities.
- Whether the implementation follows the repository's stated architecture.

### H. Testing and quality

Review:

- Unit tests.
- Integration tests.
- Database tests.
- Authentication and authorization tests.
- Multi-tenant isolation tests.
- Migration tests.
- Worker and concurrency tests.
- API contract tests.
- Test coverage of failure paths.

Run the relevant test suite and record the exact commands and results.

If tests cannot run because an environment, service, secret or dependency is unavailable, state that explicitly. Do not report unexecuted tests as passing.

## 5. Required classification

Classify every Phase 1 requirement using one of these statuses:

- **PASS** — implemented and supported by sufficient test evidence.
- **PARTIAL** — implemented but incomplete or insufficiently tested.
- **FAIL** — missing, incorrect or demonstrably broken.
- **NOT VERIFIED** — evidence or environment is insufficient to establish correctness.
- **NOT APPLICABLE** — only where the specification genuinely makes it irrelevant; explain why.

Also assign finding severity:

- **CRITICAL** — serious security exposure, cross-tenant data access, data loss or equivalent.
- **HIGH** — major correctness, security or reliability defect.
- **MEDIUM** — meaningful functional or engineering defect.
- **LOW** — minor issue or improvement.
- **INFO** — observation or documentation gap.

Do not inflate severity, but do not downgrade tenant-isolation or authentication defects.

## 6. Required deliverables

Create the following directory structure if it does not already exist:

`docs/engineering/`

Within it, maintain:

```text
docs/engineering/
  README.md
  decision-log.md
  prompts/
    phase-1-review.md
  reviews/
    phase-1-review.md
```

### A. Archive this prompt

Save the complete prompt used for this task at:

`docs/engineering/prompts/phase-1-review.md`

### B. Write the review report

Create:

`docs/engineering/reviews/phase-1-review.md`

The report must include:

1. Review date.
2. Branch name.
3. Reviewed commit SHA.
4. Working-tree state.
5. Executive summary.
6. Phase 1 task-by-task status table.
7. Findings, grouped by severity.
8. Evidence with file paths and line numbers.
9. Tests executed, exact commands and results.
10. Tests not executed and reasons.
11. Security and multi-tenant isolation assessment.
12. Database and migration assessment.
13. API and architecture assessment.
14. Reliability and operational assessment.
15. Outstanding risks.
16. Recommended remediation tasks, ordered by priority.
17. Phase 1 exit recommendation.

For each finding, include:

- Finding ID, for example `P1-001`.
- Severity.
- Affected requirement.
- Description.
- Evidence.
- Impact.
- Recommended correction.
- Suggested test to prevent regression.

Clearly distinguish verified facts from assumptions and recommendations.

### C. Maintain the decision log

Create or update:

`docs/engineering/decision-log.md`

This file is the permanent record of engineering and product decisions made during implementation.

Use this format:

| ID | Date | Decision | Context | Status | Evidence |
|---|---|---|---|---|---|

Rules:

- Only record decisions that are explicitly established by existing specifications or confirmed by an authorized project decision-maker.
- Do not turn your own recommendations into approved decisions.
- Mark unresolved matters as `OPEN`.
- Mark recommendations awaiting approval as `PROPOSED`.
- Mark confirmed decisions as `ACCEPTED`.
- Record superseded decisions rather than silently deleting them.
- Include relevant document paths, review IDs or commit references.

### D. Maintain the engineering README

Create or update:

`docs/engineering/README.md`

Explain the purpose of the engineering documentation and link to:

- The decision log.
- The prompts directory.
- The reviews directory.

Document the naming convention for future tasks, for example:

- `prompts/phase-2-1-projects.md`
- `reviews/phase-2-1-projects.md`
- `prompts/phase-3-voice-integration.md`
- `reviews/phase-3-voice-integration.md`

Every future engineering task should have an archived prompt and a corresponding execution/review report.

## 7. Important architectural questions to flag

Do not resolve these questions yourself. Identify whether they affect Phase 1 and record them as open or proposed items if appropriate.

1. The broader Voice Prototype product direction previously described Node.js for the CRM backend, while the current CRM branch implements a FastAPI/Python backend. Is this a confirmed architecture change or a prototype decision?
2. The product direction identifies Smartflo as the telephony provider, while the current implementation plan begins with browser-based voice calls. Can the current worker/API boundary accommodate Smartflo without coupling telephony to CRM business logic?
3. Does the current tenant model support the intended future multi-tenant deployment and tenant-specific integrations?
4. Are voice-worker credentials and conversation-scoped tokens sufficiently isolated?
5. Are the current API contracts suitable for a separate Python voice runtime and a future MCP/tool interface?

These are architectural observations, not permission to change the implementation.

## 8. Restrictions

During this task:

- Do not implement Phase 2.
- Do not refactor unrelated code.
- Do not change public API contracts.
- Do not modify database schemas to fix findings.
- Do not change dependencies or deployment architecture.
- Do not weaken security controls to make tests pass.
- Do not remove or rewrite existing tests merely to obtain a passing result.
- Do not make assumptions about product requirements where specifications are silent.
- Do not modify the existing CRM build plan to make the implementation appear complete.

This task should produce a reliable assessment, not conceal or pre-empt the work that the review identifies.

The only intended repository changes are the engineering documentation deliverables listed above. If a test requires temporary setup or generated files, keep those changes out of the final commit.

## 9. Final recommendation

End the report with exactly one of these recommendations:

- `PHASE 1 APPROVED FOR PHASE 2`
- `PHASE 1 APPROVED WITH CONDITIONS`
- `PHASE 1 NOT APPROVED`

Explain the evidence supporting the recommendation.

If there are CRITICAL or HIGH unresolved findings, Phase 1 should not be approved.

If there are only MEDIUM or LOW findings, explain whether they can safely be tracked as follow-up work or must be resolved before Phase 2.

## 10. Git and final response

After completing the review:

1. Inspect the final diff.
2. Confirm that only the intended engineering documentation files have changed.
3. Do not stage unrelated files.
4. Create a focused commit with the message:

   `docs: add CRM phase 1 engineering review`

5. Push the commit to the existing `crm-backend` branch, provided the branch and remote are correct and the push does not overwrite or discard remote work.
6. If the push is rejected because the remote has advanced, do not force-push. Report the situation and stop.
7. If commit or push is unavailable in the environment, leave the documentation changes in place and provide the exact commands needed to complete the operation.

In your final response, provide:

- Branch and reviewed commit SHA.
- Phase 1 recommendation.
- Summary of critical/high findings.
- Test execution summary.
- Paths to the prompt, review and decision log.
- New documentation commit SHA, if committed.
- Push status.
- The most important next action.

Do not start Phase 2 in this task.
