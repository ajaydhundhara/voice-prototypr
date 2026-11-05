# Engineering Records

This folder keeps the engineering history of the project: what each piece of engineering work was asked to do, what was done or found, and what was decided. The specifications in [`docs/specs/`](../specs/) say what to build. This folder records how the build went and why.

## Contents

| Path | What it holds |
|---|---|
| [`decision-log.md`](decision-log.md) | The permanent log of engineering and product decisions, each `OPEN`, `PROPOSED`, `ACCEPTED` or `SUPERSEDED`, with its evidence |
| [`prompts/`](prompts/) | The complete instruction given for each engineering task, archived word for word |
| [`reviews/`](reviews/) | The report for each task: an execution report for build work, or a review report for reviews |

Records so far:

| Task | Prompt | Report |
|---|---|---|
| CRM Phase 1 engineering review (2026-11-05) | [`prompts/phase-1-review.md`](prompts/phase-1-review.md) | [`reviews/phase-1-review.md`](reviews/phase-1-review.md) |

## Rules

- **Every engineering task gets two files with the same name:** the archived prompt in `prompts/` and its report in `reviews/`. The prompt is saved before work starts and is not edited afterwards. The report states the branch, the commit reviewed or produced, what was run, and the results.
- **Decisions go in the decision log, not in reports alone.** A report may recommend something. The log records it as `PROPOSED` until an authorised decision-maker accepts it. Rows are never deleted; a changed decision gets a new row, and the old one is marked `SUPERSEDED by D-xxx`.
- **Evidence over assertion.** Reports cite file paths with line numbers, commands with their exact output, and finding IDs. Anything not executed is labelled as not executed.
- **Finding IDs** are prefixed by phase and numbered: `P1-001`, `P1-002`, …; `P2-001`, … for Phase 2. When a later report re-checks a finding, it refers to the same ID.

## Naming convention

`<phase>[-<task>]-<short-subject>.md`, in lowercase with hyphens. The same name is used in `prompts/` and `reviews/`.

| Kind of task | Prompt | Report |
|---|---|---|
| A whole-phase review | `prompts/phase-1-review.md` | `reviews/phase-1-review.md` |
| One build task (plan task 2.1, projects) | `prompts/phase-2-1-projects.md` | `reviews/phase-2-1-projects.md` |
| A phase-wide piece of work | `prompts/phase-3-voice-integration.md` | `reviews/phase-3-voice-integration.md` |
| Fixing review findings | `prompts/phase-1-remediation.md` | `reviews/phase-1-remediation.md` |
| Re-reviewing after fixes | `prompts/phase-1-re-review.md` | `reviews/phase-1-re-review.md` |

Task numbers follow [`docs/specs/crm-build-plan.md`](../specs/crm-build-plan.md).
