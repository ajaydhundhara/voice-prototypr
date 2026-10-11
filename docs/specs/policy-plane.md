# Policy Plane

Status: architecture proposed 2026-09-28. The data model, loader checks, price freshness, call brief, and generated test set are implemented in `src/policy_plane/`; ingestion, the review screen, runtime guards, and the stage machine are not. Refines the [conversation and policy](conversation-policy.md) and [contracts](contracts.md) specifications for a developer that launches several projects a year. First project: [ATS HomeKraft Grandstand](../../projects/ats-homekraft/grandstand/project.yaml), with tenant policy [ats-homekraft](../../projects/ats-homekraft/tenant.yaml).

## Purpose

The policy plane decides what the voice agent may say and do on a call. It has two layers with different owners and change rates:

| Layer | Scope | Examples | Changes |
|---|---|---|---|
| Tenant policy | One per developer, shared by all its projects | Disclosure, prohibited claims, escalation rules, qualification fields, persona, calling rules | Rarely; legal/compliance review |
| Project knowledge | One per project, many per tenant | Location, connectivity, unit types and areas, prices, charges, payment plans, amenities, offers | Every launch, price revision, or offer |

Agent code never contains project facts or project-specific prompts. A new project is new data, validated and published, not a code change.

## Decisions

1. **Hybrid control.** Code owns the call stages, allowed actions, and output checks. The LLM interprets the caller and phrases replies from approved facts. Critical values (prices, areas, charges, dates) are spoken through deterministic templates and calculators, not generated.
2. **Typed facts, not prose.** Every fact is a typed value with its source document and page, validity dates, and a speak policy. Prose-only knowledge (the `sw-agent` Kalistaa file) cannot be checked by an output guard.
3. **No ProbLog.** In-call decisions are hard rules plus LLM intent classification with confidence thresholds. Probabilistic logic adds cost without benefit here; `sw-agent` used it only for multi-day lead planning, through a custom evaluator.
4. **Facts in context, not retrieval, per call.** A published project renders to a compact brief of roughly 2–4k tokens that is cached per version and placed in the prompt. Retrieval is added only when a project's documents outgrow that budget. Tools are for actions (visit request, human follow-up), not fact lookup, because each tool round trip adds LLM latency.
5. **Humans publish.** Extraction may be automated, but a project version reaches callers only after that project's project manager approves it and its generated test set passes. The approver's identity and time are stored on the version.

## Data model

```text
tenant ─┬─ tenant policy (versioned)
        └─ project ─┬─ source documents (immutable, checksummed, ranked)
                    └─ project version (draft → in_review → published → superseded | revoked)
                          └─ facts (typed, cited, speak policy, validity)
```

### Source documents

Each upload is stored once with a SHA-256 checksum, kind, effective date, and authority rank. When sources disagree, the higher rank wins and the conflict is recorded for review; an unresolved conflict makes the affected fact unspeakable.

| Rank | Kind | Example |
|---|---|---|
| 1 | Regulatory | RERA registration, approvals |
| 2 | Commercial | Price list, payment plan, offer letter |
| 3 | Brochure | Opportunity document, floor plans |
| 4 | Marketing message | WhatsApp or email text from the developer or a channel partner |

### Fact domains

Every project uses the same domains so that templates, guards, and tests are project-agnostic:

| Domain | Contents |
|---|---|
| `identity` | Name, developer, promoter, phase, RERA number and date, licence |
| `location` | Sector, city, road access |
| `connectivity` | Places with travel time, basis, and `status: current | under_construction | proposed` |
| `development` | Land area, towers, homes, open area, density, clubhouse, design partners |
| `units` | Type, total area, RERA carpet area, balcony area (never merged or substituted) |
| `pricing` | Per unit type: rate basis, base price, inclusions, discounts, net price, what is excluded, validity |
| `charges` | PLC tables, parking, power backup, other charges and whether each is quantified |
| `payment_plans` | Named plans, stages with percentages and time conditions |
| `amenities` | Grouped lists |
| `offers` | Time-bound discounts or schemes, with approved wording and expiry |
| `investment_claims` | Rental or assured-return schemes; off unless legal-approved wording exists |
| `restricted` | Content that must never be spoken, such as bank account details |
| `unknown` | Questions callers ask that no source answers (possession date, maintenance rate) |

### Speak policy

Each fact carries one of:

| Policy | Agent behavior |
|---|---|
| `speak` | May state it |
| `speak_with_caveat` | Must include the attached caveat, for example "travel time is indicative" or "other charges extra" |
| `handoff` | Acknowledge and create a human follow-up; do not state a value |
| `never` | Do not state; redirect to official channels |

Facts past `valid_until`, from a revoked version, or with an open conflict are treated as `handoff` automatically.

## Ingestion and publication

```text
upload ─► checksum + register source ─► extract candidate facts ─► validate ─► detect conflicts
       ─► operator review and approval ─► generate test set ─► run tests ─► publish immutable version
```

- **Extract.** Brochures and price lists are often image-only PDFs (both Grandstand files are). Extraction uses a vision-capable model and produces candidate facts with page citations and confidence; nothing extracted is trusted until approved.
- **Validate.** Schema checks plus domain checks: rate × area equals base price, discount and net price agree, payment-plan stages sum to 100 %, carpet area ≤ total area, validity dates present.
- **Conflicts.** Cross-source comparison per field; the review screen shows each disagreement with both citations and the rank-based proposal.
- **Test set.** Generated from approved facts: one question per speakable fact with the exact expected value, one per `handoff`/`never` fact expecting a refusal or follow-up, plus tenant-policy scenarios. Publication is blocked until it passes.
- **Lifecycle.** A new price list creates a new version; the previous one is superseded. Revocation takes effect on the next turn of any call pinned to that version.

## Runtime

1. **Bind.** A call is bound to one tenant and project by campaign, dialled number, or explicit choice, and pinned to the published tenant-policy and project versions at call start. Both identifiers are stamped on every decision.
2. **Assemble context.** The rendered project brief (speakable facts with caveats, the list of handoff topics, and a pointer that restricted content exists) plus the current stage's instructions.
3. **Understand.** The LLM returns a structured result: intent (question, qualification answer, opt-out, human request, off-topic), fact references, and extracted qualification values.
4. **Decide.** The stage machine (disclosure → discovery → questions → qualification → visit request → close) selects allowed actions; unknown or `handoff` topics produce a follow-up request.
5. **Speak.** Deterministic templates and calculators render critical values; the LLM phrases the rest.
6. **Guard.** Before synthesis, every number, area, price, and date in the reply must match a fact the call may state; banned claims (guaranteed returns, appreciation promises, legal/tax/loan advice, discriminatory screening) are rejected; required caveats must be present. Failure falls back to a safe line and, where relevant, a follow-up.

Calculators answer derived questions exactly, for example the PLC for a given tower and floor, or base price plus an extra parking space, and always state what the result excludes.

## Many projects per tenant

- Each project brief is independent and small, so adding a project does not grow any call's prompt.
- A tenant catalog (name, location, configuration, price band, status) lets the agent acknowledge questions about another project and create a follow-up, without loading that project's facts.
- Calls about an unpublished or expired project are refused politely with a follow-up.
- Tests run per project version; a tenant-policy change reruns every published project's tests.

## Lessons from the Grandstand sample

| Finding | Design response |
|---|---|
| The pasted marketing text disagrees with the RERA-numbered documents on sector, configurations, sizes, towers, land, and open area | Authority ranking and conflict review; marketing text never overrides rank 1–3 sources |
| "Size" in the price list is total area; RERA carpet area is much smaller | Separate typed area fields; guard rejects area substitution |
| "Total price excluding GST" still excludes PLC, EDC/IDC, IFMS, club, and other charges per the notes | Pricing records carry an explicit exclusions list; price templates always mention it |
| The price list has an effective date but no expiry | Tenant policy `max_price_age_days` (default 30) after which prices and offers need reconfirmation |
| The price list contains bank account details for payments | `restricted`, speak policy `never`; the agent directs callers to official channels |
| Connectivity includes proposed infrastructure and indicative travel times | `status` and caveats per connectivity fact |
| "Rising value" marketing | Appreciation claims are banned by tenant policy regardless of source wording |
| No rental or assured-return scheme appears in the sources | `investment_claims` stays empty; questions become follow-ups |
| No possession date, maintenance rate, or inventory availability | Listed under `unknown`; handled as follow-ups |

## Storage

The prototype loads project versions from reviewed YAML files validated against the schema. Task 2's PostgreSQL store later holds sources, versions, facts, approvals, and conflicts, with the same schema; YAML remains the import and export format.

## Open questions

1. Resolved 2026-09-28: the pasted highlights likely describe a different project and are excluded from Grandstand. Sources must be registered against a specific project, so text is never attached to the wrong one.
2. Resolved 2026-09-29 as a provisional default: `max_price_age_days: 30` in tenant policy, applied to prices and offers. A price or offer stops being quoted 30 days after its effective date or last reconfirmation, or at its own stated expiry if earlier; the project manager resets the clock by reconfirming or uploading a new list. Revisit once real revision frequency is known.
3. Resolved 2026-09-28: the project manager approves each project version. Still open: whether pricing and offer changes need a second approver.
4. Will investment or rental schemes ever be offered, and who provides the legal-approved wording?
5. Should real project documents live in this repository, or in a separate private store?
