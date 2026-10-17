# Real-Estate Voice Agent Specifications

Status: proposed architecture, 2026-09-26. Only the [browser voice plane](browser-voice-plane.md) speech harness is implemented; the architecture, policy, and contracts below are not. These specifications derive from the root handoff and audit and the selected reference files listed in [reference review](reference-review.md).

## Reading order

1. [Architecture](architecture.md): scope, components, ownership, deployment boundaries.
2. [Conversation and policy](conversation-policy.md): permitted behavior, configuration lifecycle, voice execution.
3. [Data and API contracts](contracts.md): records, commands, events, consistency.
4. [Delivery and acceptance](delivery-plan.md): milestones, executable scenarios, open decisions.
5. [Reference review](reference-review.md): evidence and reuse decisions.
6. [Browser voice plane](browser-voice-plane.md): the implemented speech harness, its decisions and known limits.
7. [Browser prototype task plan](browser-prototype-plan.md): the next milestone's ordered tasks and completion criteria.
8. [Policy plane](policy-plane.md): proposed tenant policy and multi-project knowledge architecture, with a worked example.
9. [Call script](call-script.md): Call 1 (introduction and brochure) and Call 2 (follow-up and site visit), line by line.
10. [CRM backend plan](crm-backend.md): proposed schema, API, voice-agent connection, agent layer, and build phases for the CRM backend.
11. [CRM schema](crm-schema.md): every proposed table and column behind the backend plan.
12. [CRM API](crm-api.md): every proposed route, who may call it, the live-stream events, the error codes, the voice worker's routes and the webhooks.
13. [CRM screens](crm-ui.md): the eleven screens drawn to check the backend, what each shows, where its data comes from and what each control calls. Images and the Figma link are in [docs/design/crm-screens](../design/crm-screens/README.md).
14. [CRM build plan](crm-build-plan.md): the order to build the CRM backend in, task by task, with what each task must prove and which tables each phase creates.

## Product objective

Build a Hinglish property enquiry assistant that answers from approved project information, captures qualification, arranges site visits, and hands conversations to sales staff. Operators must be able to configure, test, publish, and audit policies without changing prompts or application code for every project.

The user selected the browser prototype as the first milestone. Follow the ordered browser prototype task plan. Inbound phone service and consented outbound callbacks remain later proposed stages.

Start with one pilot organization and project while enforcing tenant boundaries throughout. Do not copy the reference project's real customer data, credentials, model assets, or recordings. Spaze Kalistaa is reference evidence, not the selected pilot or a verified current source of property facts.

## Specification conventions

“Must” describes a proposed implementation invariant. “Proposed” values require product validation. Open decisions do not silently become production defaults. Vendor capabilities, legal requirements, and commercial terms have not been independently verified in this file-scoped review; the handoff's claims are not treated as authoritative requirements.

No calls, messages, installations, deployments, or source-code changes are authorized by these documents. Implementation can proceed in a subsequent work phase after the intended milestone and architecture decisions are settled.
