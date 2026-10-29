# CRM Backend: Database Schema

Status: proposed, 2026-10-12. Nothing is implemented. This is the column-level detail behind the schema section of the [CRM backend plan](crm-backend.md); the plan explains why each group exists, and this file lists what each table holds.

## Conventions

- Every table has `id uuid` as its primary key and `created_at timestamptz`. They are not repeated below.
- Every table except `users` and `sessions` has `tenant_id uuid not null`, is covered by a row-level security policy on it, and includes it in its foreign keys and unique indexes. It is not repeated below.
- A table marked **edited** also has `updated_at timestamptz` and `revision int`; an update must state the revision it expects.
- A table marked **append-only** is never updated or deleted from in normal operation. The database enforces it: the application role has no `UPDATE` or `DELETE` right on these tables, and the few marked "apart from …" have a trigger that allows only the columns named.
- A table marked **derived** can be rebuilt from other tables.
- `users` and `sessions` are not covered by row security: a person belongs to several workspaces, and a session is found by its cookie before the workspace is known. They are read only through the identity module, which always goes through `memberships`.
- Five lookups must work before a workspace is named, or across all of them: a person's memberships at sign-in, a one-time link by its token, a workspace by its slug, and leasing and failing jobs. Each is a narrow `SECURITY DEFINER` function (`crm_login_memberships`, `crm_user_token`, `crm_tenant_id_by_slug`, `crm_lease_jobs`, `crm_fail_exhausted_jobs`) owned by `crm_definer`, a role that cannot sign in and alone may bypass row security.
- Times are `timestamptz` in UTC. Money is `bigint` paise. Phone numbers are `text` in E.164. Flexible content is `jsonb`.
- A column ending `_id` references the table it names. `actor_type` with `actor_id` names who did something: `user` (a user id), `ai` (an agent run id, or a conversation id for the voice agent), `automation` (a rule id) or `system`.
- A status column is `text` with a check constraint listing the values shown.

## How the tables connect

```text
tenants
 ├─ memberships ── users ── sessions, user_tokens, notifications, push_devices
 ├─ projects ── project_versions ── reconfirmations
 │      └─ materials ── material_versions ── files
 ├─ playbook_versions
 ├─ channel_accounts ── whatsapp_templates
 ├─ pipelines ── pipeline_stages
 ├─ contacts
 │    ├─ contact_points, consents, suppressions
 │    ├─ enquiries ── ad_sources
 │    ├─ opportunities ── stage_changes, tasks, appointments
 │    ├─ observations, notes, taggings ── tags
 │    ├─ conversations ── turns, conversation_events, summaries
 │    ├─ messages ── message_status_events
 │    ├─ events                       the one history everything else is read from
 │    └─ contact_stats, thread_reads, ai_dispatch
 ├─ action_requests ── jobs
 ├─ agent_runs ── agent_steps, briefs
 │      └─ suggestions ── interventions
 └─ audit_events, webhook_events, followup_rules, autonomy_policies, ai_switches, imports, lost_reasons,
    idempotency_keys
```

## Identity

```text
tenants                    one business workspace                         edited
  name               text
  slug               text         unique
  timezone           text         for example Asia/Kolkata
  status             text         active | suspended
  settings           jsonb        working hours, retention periods, limits per customer
                                  (contacts a day, call attempts a day, hold after unanswered calls),
                                  the default owner of new leads, calling hours and days, holidays,
                                  calls a day for the workspace, and whether calls may be dispatched
                                  at all (the kill switch)

users                      a person who signs in; not tied to one tenant  edited
  email              citext       unique
  name               text
  password_hash      text
  status             text         active | disabled
  last_login_at      timestamptz

memberships                a user's place in one tenant                   edited
  user_id            uuid
  roles              text[]       admin, manager, salesperson, content_editor, approver
  status             text         invited | active | removed
                                  unique (tenant_id, user_id)

sessions                   a signed-in browser
  user_id            uuid
  tenant_id          uuid         the workspace this session acts in
  token_hash         text         the cookie value is never stored
  last_seen_at       timestamptz
  expires_at         timestamptz
  revoked_at         timestamptz

api_tokens                 a key for an integration or an AI client
  name               text
  token_hash         text
  scopes             text[]
  created_by         uuid         user
  expires_at         timestamptz
  revoked_at         timestamptz
  last_used_at       timestamptz

user_tokens                a one-time link
  user_id            uuid
  purpose            text         invitation | password_reset
  token_hash         text
  expires_at         timestamptz
  used_at            timestamptz

notifications              something a user should be told                edited (read state only)
  user_id            uuid
  type               text         task_overdue, suggestion_waiting, delivery_failed, message_received, ...
  title              text
  entity_type        text
  entity_id          uuid
  read_at            timestamptz

push_devices               a phone or browser to push notifications to
  user_id            uuid
  platform           text         android | ios | web
  token              text
  last_seen_at       timestamptz
  revoked_at         timestamptz

audit_events               who changed what                               append-only
  occurred_at        timestamptz
  actor_type         text
  actor_id           uuid
  action             text         for example opportunity.stage_changed
  entity_type        text
  entity_id          uuid
  before             jsonb
  after              jsonb
  request_id         text
```

## Catalog

```text
projects                   something the business sells                   edited
  slug               text         unique per tenant
  name               text
  city               text
  locality           text
  status             text         active | archived
  timezone           text
  current_version_id uuid         the published project_versions row, if any

project_versions           one version of a project's facts               append-only once published
  project_id         uuid
  version            int          unique (project_id, version)
  status             text         draft | in_review | published | superseded | revoked
  document           jsonb        the facts, in the shape of today's project.yaml
  checksum           text
  created_by         uuid         user
  approved_by        uuid         user
  approved_at        timestamptz
  published_at       timestamptz
  revoked_at         timestamptz
  check_results      jsonb        problems found, and how the generated test questions went

reconfirmations            a person confirming that prices still hold     append-only
  project_version_id uuid
  part               text         pricing, or the id of an offer
  confirmed_by       uuid         user
  confirmed_at       timestamptz  freshness counts from the later of this and the version's own date
  note               text

playbook_versions          one version of the call scripts and rules      append-only once published
  version            int          unique per tenant
  status             text         draft | in_review | published | superseded | revoked
  document           jsonb        in the shape of today's tenant.yaml
  checksum           text
  created_by         uuid
  approved_by        uuid
  approved_at        timestamptz
  published_at       timestamptz

materials                  a file the agent or a salesperson may send     edited
  project_id         uuid         empty for company-wide material
  kind               text         brochure | floor_plan | price_sheet | location | other
  title              text
  status             text         draft | approved | retired
  current_version_id uuid         the approved material_versions row

material_versions          one upload of a material
  material_id        uuid
  version            int          unique (material_id, version)
  file_id            uuid
  approved_by        uuid
  approved_at        timestamptz
  whatsapp_media_id          text         the id WhatsApp gave the uploaded file
  whatsapp_media_expires_at  timestamptz  re-upload before this

files                      a stored object
  storage_key        text         path in private storage
  original_name      text
  content_type       text
  size_bytes         bigint
  sha256             text
  purpose            text         material | import | media: decides the allowed types and size
  created_by         uuid
```

## CRM

```text
contacts                   one person                                     edited
  display_name       text
  preferred_language text
  city               text
  first_enquiry_id   uuid
  merged_into_id     uuid         set when a duplicate is merged into another contact
  deleted_at         timestamptz

contact_points             a way to reach a contact
  contact_id         uuid
  kind               text         phone | whatsapp | whatsapp_user | email
  value              text         E.164 number, email address, or for whatsapp_user Meta's
                                  business-scoped user id (BSUID), which arrives even when the
                                  customer hides their number; unique (tenant_id, kind, value)
  is_primary         boolean
  verified_at        timestamptz  for example when the caller confirmed their WhatsApp number

consents                   permission to contact, with its evidence       append-only
  contact_id         uuid
  channel            text         voice | whatsapp
  purpose            text         for example marketing, service
  status             text         granted | withdrawn
  wording            text         what the customer agreed to, as said or shown
  evidence_event_id  uuid         the enquiry, turn or message that shows it
  occurred_at        timestamptz
  expires_at         timestamptz

suppressions               do not contact                                 append-only apart from lifting
  contact_id         uuid
  scope              text         all | voice | whatsapp
  reason             text
  evidence_event_id  uuid
  effective_at       timestamptz
  lifted_at          timestamptz
  lifted_by          uuid         user
  lifted_evidence    text         the explicit re-authorisation

enquiries                  an inbound lead, as it arrived                 append-only
  contact_id         uuid
  project_id         uuid         empty until the ad or form is mapped to a project
  source             text         meta_ad | portal | website | walk_in | referral | manual | import
  campaign           text
  ad_source_id       uuid
  message_id         uuid         the first WhatsApp message, when it arrived that way
  raw_payload        jsonb
  consent_text       text
  received_at        timestamptz

ad_sources                 an advertisement that sends people to WhatsApp  edited
  provider_ad_id     text         unique per tenant
  kind               text         ad | post
  body               text
  media_file_id      uuid
  project_id         uuid         empty until a person assigns it
  first_seen_at      timestamptz
  archived_at        timestamptz

imports                    one file import and what happened to each row
  file_id            uuid
  kind               text         enquiries
  mapping            jsonb        which column is which field
  status             text         running | finished | failed
  created_count      int
  updated_count      int
  skipped_count      int
  failed_count       int
  row_results        jsonb        for each row: created, updated, skipped or failed, and why
  started_by         uuid         user
  finished_at        timestamptz

pipelines                  a named sequence of stages                     edited
  name               text
  is_default         boolean

pipeline_stages            one stage                                      edited
  pipeline_id        uuid
  name               text         the workspace's own label
  position           int
  category           text         new | contacted | interested | appointment | visited |
                                  negotiation | won | lost  (fixed, so rules work everywhere)
  is_terminal        boolean

opportunities              one contact's buying journey for one project   edited
  contact_id         uuid
  project_id         uuid         empty until the project is known
  pipeline_id        uuid
  stage_id           uuid
  status             text         open | paused | won | lost
  owner_user_id      uuid
  source_enquiry_id  uuid
  lost_reason        text
  paused_until       timestamptz
  next_action_at     timestamptz
  last_activity_at   timestamptz
  first_contacted_at timestamptz  the first two-way conversation; measures speed of response
  closed_at          timestamptz
  booking_reference  text         required to mark it booked
  booked_unit        text
                                  one open opportunity per (contact_id, project_id), and at most
                                  one open opportunity without a project per contact

lost_reasons               the reasons offered when a lead is lost        edited
  name               text
  position           int
  active             boolean

stage_changes              every move between stages                      append-only
  opportunity_id     uuid
  from_stage_id      uuid
  to_stage_id        uuid
  actor_type         text
  actor_id           uuid
  reason             text
  evidence_event_id  uuid
  occurred_at        timestamptz

observations               one thing learned about a customer             append-only
  contact_id         uuid
  opportunity_id     uuid         empty when it is about the person, not one project
  field              text         budget_min, budget_max, bhk, purpose, timeline, loan_needed,
                                  decision_maker, objection, visit_preference, ...
  value              jsonb        typed value
  original_phrase    text         what was actually said
  source             text         customer_confirmed | salesperson | ai_inferred
  confidence         numeric
  conversation_id    uuid
  turn_id            uuid
  superseded_by_id   uuid         a later observation of the same field
  actor_type         text
  actor_id           uuid

tasks                      work for a person                              edited
  type               text         callback | confirm_visit | answer_query | failed_delivery |
                                  ai_call_due | identity_review | general
                                  (identity_review: a WhatsApp user id and a phone number that
                                  may be the same person, waiting for a person to merge them)
  title              text
  detail             text
  contact_id         uuid
  opportunity_id     uuid
  assignee_user_id   uuid
  due_at             timestamptz
  status             text         open | done | cancelled
  origin_type        text         user | ai | automation
  origin_id          uuid
  completed_at       timestamptz
  completed_by       uuid
  outcome_note       text

appointments               a meeting with the customer                    edited
  opportunity_id     uuid
  contact_id         uuid
  type               text         site_visit
  status             text         requested | proposed | confirmed | completed | no_show | cancelled
  preferred_day      text         as the customer said it, for example Sunday
  preferred_window   text         morning | afternoon | evening
  scheduled_start    timestamptz  set when a time is proposed or confirmed
  scheduled_end      timestamptz
  location           text
  assignee_user_id   uuid
  origin_conversation_id  uuid
  origin_turn_id     uuid
  confirmed_by       uuid         user
  confirmed_at       timestamptz

notes                      free text by a salesperson                     edited
  contact_id         uuid
  opportunity_id     uuid
  conversation_id    uuid
  body               text
  author_user_id     uuid
  agent_visible      boolean      false by default: the AI never reads it

tags                       a label the team invents                       edited
  name               text         unique per tenant
  color              text

taggings                   a tag on something
  tag_id             uuid
  entity_type        text         contact | opportunity | conversation
  entity_id          uuid
  actor_type         text
  actor_id           uuid
                                  unique (tag_id, entity_type, entity_id)

contact_stats              counters per contact                           derived
  contact_id         uuid         primary key
  messages_in        int
  messages_out       int
  calls_in           int
  calls_out          int
  last_inbound_at    timestamptz  also tells whether the WhatsApp window is open
  last_outbound_at   timestamptz
  stats_date         date         the day the three counters below refer to
  contacts_today     int          outbound messages and calls
  call_attempts_today int
  unanswered_calls   int

thread_reads               how far a user has read a contact's thread     edited
  user_id            uuid
  contact_id         uuid         unique (user_id, contact_id)
  read_up_to         timestamptz
```

## Conversations and chat

```text
conversations              one call (later also a bounded AI chat)        edited
  contact_id         uuid
  opportunity_id     uuid
  channel            text         browser_voice | phone_voice | whatsapp | manual_phone
                                  (manual_phone: a call a person made and logged themselves)
  direction          text         outbound | inbound
  purpose            text         the call type in the playbook, for example intro
  status             text         created | active | ended | failed
  owner              text         bot | human | handoff_pending
  ownership_epoch    int          rises on every takeover or return; stale actions are refused
  outcome            text         for example BROCHURE_SENT, NOT_INTERESTED, INDETERMINATE
  ended_reason       text         script_complete, room_disconnected, ...
  project_version_id   uuid       the facts this call was pinned to
  playbook_version_id  uuid       the script this call was pinned to
  started_by_user_id uuid
  room_name          text         the media room
  started_at         timestamptz
  ended_at           timestamptz
  duration_seconds   int
  recording_file_id  uuid
  simulated          boolean

turns                      one thing said in a call                       append-only
  conversation_id    uuid
  seq                int          unique (conversation_id, seq)
  speaker            text         customer | agent | salesperson | system
  text               text
  started_at         timestamptz
  ended_at           timestamptz
  complete           boolean      false when it was cut off
  interrupted        boolean
  origin             text         scripted | model | human
  fallback_reason    text         set when a model's turn was replaced by a safe line: missing_json,
                                  invalid_json, schema_failed, disallowed_action, too_long, timeout
  metrics            jsonb        timings for this turn

conversation_events        what the voice engine reported                 append-only
  conversation_id    uuid
  seq                int          unique (conversation_id, seq)
  kind               text         state, metric, error, action_requested, call_ended, ...
  payload            jsonb
  occurred_at        timestamptz

summaries                  the written record of a conversation           append-only
  conversation_id    uuid
  body               jsonb        wants, questions, objections, commitments, next step
  text               text         the same as a short paragraph
  agent_run_id       uuid
  model              text
  prompt_version     text

messages                   one WhatsApp message, in or out                edited (status only)
  contact_id         uuid         a thread is one contact with one channel account
  channel_account_id uuid
  conversation_id    uuid         empty unless it belongs to a bounded AI chat
  direction          text         in | out
  kind               text         text | template | document | image | audio | video |
                                  location | interactive | reaction
  body               text
  template_id        uuid
  template_params    jsonb
  material_version_id uuid
  media_file_id      uuid
  provider_message_id text        the id WhatsApp gave it; unique
  client_message_id  text         made by the browser, so a retry is not a second message
  reply_to_message_id uuid
  status             text         received | queued | submitted | sent | delivered | read | failed
  error_code         text
  error_detail       text
  sender_type        text         customer | user | ai | automation
  sender_id          uuid
  action_request_id  uuid         the action that caused it, if any
  classification     text         for inbound: question, opt_out, visit_request, ... or indeterminate
  classification_confidence numeric
  simulated          boolean
  sent_at            timestamptz
  delivered_at       timestamptz
  read_at            timestamptz

message_status_events      each status report for a message               append-only
  message_id         uuid
  status             text
  error_code         text
  provider_timestamp timestamptz
  webhook_event_id   uuid

webhook_events             every webhook exactly as received              append-only apart from processing marks
  provider           text         whatsapp, later others
  channel_account_id uuid         empty until the payload is routed
  signature_valid    boolean
  dedupe_key         text         unique
  payload            jsonb
  received_at        timestamptz
  processed_at       timestamptz
  attempts           int
  last_error         text

channel_accounts           one of the business's WhatsApp numbers         edited
  kind               text         whatsapp
  provider           text         meta_cloud, or a reseller's name
  phone_number_id    text         unique; how a webhook finds its tenant
  business_account_id text
  display_number     text
  credentials_encrypted bytea
  status             text         active | disabled
  quality_rating     text

whatsapp_templates         an approved message template                   edited
  channel_account_id uuid
  name               text
  language           text
  category           text         marketing | utility | authentication
  status             text         approved | pending | rejected | paused
  components         jsonb
  provider_template_id text
  used_for           text         brochure, visit_confirmation, ...
  synced_at          timestamptz
```

## Actions, jobs and history

```text
action_requests            one thing the platform was asked to do         edited
  type               text         send_material | request_visit | create_task | suppress_contact |
                                  record_observation | change_stage | send_message | schedule_followup
  arguments          jsonb
  idempotency_key    text         unique per tenant
  status             text         requested | awaiting_approval | authorized | rejected | queued |
                                  submitted | succeeded | failed | unknown | cancelled
  actor_type         text         who asked
  actor_id           uuid
  contact_id         uuid
  opportunity_id     uuid
  conversation_id    uuid
  suggestion_id      uuid
  evidence_event_ids uuid[]       what justifies it
  ownership_epoch    int          the conversation's epoch when it was asked
  allowed_by         text         person_approval | policy | user_command
  approved_by_user_id uuid
  checks             jsonb        each check that ran and its result
  result             jsonb
  error_code         text
  attempts           int

jobs                       background work, including the outbox
  topic              text
  payload            jsonb
  dedupe_key         text
  available_at       timestamptz
  leased_by          text
  lease_expires_at   timestamptz
  attempts           int
  max_attempts       int
  last_error         text
  done_at            timestamptz
  failed_at          timestamptz  set when the last attempt failed; the job is not run again

idempotency_keys           a write that may be sent twice, and its first answer
  key                text         the Idempotency-Key header
  actor_type         text
  actor_id           uuid
  method             text
  path               text
  request_hash       text         a repeat with a different body is refused
  response_status    int
  response_body      jsonb
  completed_at       timestamptz  empty while the first request is still running
  expires_at         timestamptz  at least 24 hours after it was created
                                  unique (tenant_id, actor_id, key)

events                     the one history                                append-only
  position           bigint       identity; orders the history for the live stream's replay
  contact_id         uuid         empty for events that concern no contact
  opportunity_id     uuid
  conversation_id    uuid
  occurred_at        timestamptz
  actor_type         text         customer | user | ai | system | transport
  actor_id           uuid
  type               text         enquiry.received, conversation.ended, turn.completed,
                                  message.received, message.status, action.succeeded,
                                  stage.changed, task.created, suggestion.created, ...
  source_type        text         the table holding the full record
  source_id          uuid
  payload            jsonb        a small summary; the full record stays in its own table
  simulated          boolean

followup_rules             what should happen next, and when              edited
  name               text
  trigger_event_type text
  conditions         jsonb
  effect_type        text         create_task | suggest_call | suggest_message
  effect_args        jsonb
  delay_minutes      int
  max_overdue_hours  int          past this, review instead of running
  enabled            boolean
```

## Agent layer

```text
agent_runs                 one piece of AI work
  agent              text         post_call | opportunity_brief | reply_draft |
                                  message_classifier | daily_plan | copilot
  trigger_type       text         event | schedule | user
  trigger_id         uuid
  contact_id         uuid
  opportunity_id     uuid
  conversation_id    uuid
  user_id            uuid         for the copilot
  status             text         running | completed | failed | cancelled
  mode               text         live | shadow (a shadow run is stored and compared with the live
                                  run for the same trigger, and never creates a suggestion or action)
  compared_run_id    uuid         for a shadow run, the live run it shadows
  model              text
  prompt_version     text
  input_tokens       int
  output_tokens      int
  cached_tokens      int
  cost_micro_usd     bigint
  started_at         timestamptz
  finished_at        timestamptz
  error              text

agent_steps                each model call and tool call in a run         append-only
  run_id             uuid
  seq                int
  kind               text         model_call | tool_call | tool_result
  name               text
  input              jsonb
  output             jsonb
  duration_ms        int

suggestions                something the AI proposes                      edited
  run_id             uuid
  kind               text         stage_change | task | appointment | message_draft |
                                  observation | followup_call | material_send
  contact_id         uuid
  opportunity_id     uuid
  assignee_user_id   uuid         whose inbox it appears in; the lead's owner by default
  proposed_action    jsonb        the action type and its arguments
  reason             text
  evidence_event_ids uuid[]
  considered         jsonb        other actions it weighed
  blocked            jsonb        actions it could not take, with the reason for each
  confidence         numeric
  status             text         pending | approved | edited | rejected | superseded |
                                  expired | auto_applied
  decided_by_user_id uuid
  decided_at         timestamptz
  final_action       jsonb        what was actually approved, when it was edited
  action_request_id  uuid
  expires_at         timestamptz

interventions              a person correcting or overriding the AI       append-only
  kind               text         edit | reject | deny_call | takeover | return_control |
                                  take_back | pause | correct_outcome
  contact_id         uuid
  opportunity_id     uuid
  conversation_id    uuid
  suggestion_id      uuid
  agent_run_id       uuid
  user_id            uuid
  reason_label       text         safety | wrong_context | tone | policy | timing | repetitive |
                                  customer_fatigue | preference | transport | other
  severity           text
  note               text
  affected_event_ids uuid[]
  started_at         timestamptz
  ended_at           timestamptz

ai_dispatch                whether the AI may work on a contact           edited
  contact_id         uuid
  opportunity_id     uuid         empty means the whole contact
  state              text         allowed | held | taken_back
  hold_until         timestamptz
  hold_until_reply   boolean      lifted when the customer next writes or calls
  reason             text
  set_by_user_id     uuid
  lifted_at          timestamptz

autonomy_policies          how far the AI may go, per kind of action      edited
  action_type        text         unique per tenant
  mode               text         suggest | apply_with_undo | apply
  conditions         jsonb

ai_switches                the two workspace-wide switches                edited
  approve_everything boolean      true by default; overrides autonomy_policies
  shadow_versions    jsonb        per agent, a candidate prompt or model version run in shadow
                                  beside the live one
  paused             boolean
  pause_reason       text
  changed_by         uuid         user
  changed_at         timestamptz
                                  one row per tenant

briefs                     a written summary that is kept and refreshed   edited
  subject_type       text         opportunity (the lead brief) | user_day (a salesperson's plan)
  subject_id         uuid
  for_date           date         for a day plan
  body               jsonb        the points, each with the events it rests on
  text               text
  agent_run_id       uuid
  generated_at       timestamptz
  stale              boolean      set when something changed after it was written

copilot_threads            a chat between a user and the assistant        edited
  user_id            uuid
  title              text
  last_message_at    timestamptz

copilot_messages           one message in that chat                       append-only
  thread_id          uuid
  seq                int
  role               text         user | assistant
  content            jsonb        text and tool calls
  agent_run_id       uuid
```
