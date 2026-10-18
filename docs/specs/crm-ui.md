# CRM Web App: Screens

Status: proposed, 2026-10-13. Nothing is implemented. Eleven desktop screens were drawn in Figma on 2026-10-12 to test the [CRM backend plan](crm-backend.md) against a salesperson's working day. This file records what each screen shows, where each part gets its data and what each control calls, so the web app can be built from it later. Routes are defined in [crm-api.md](crm-api.md) and tables in [crm-schema.md](crm-schema.md).

The screens are checking mockups. What is on each screen and what it needs from the backend is settled enough to build against. The visual design is not final, and no web framework has been chosen.

## Where the designs are

- Figma (the editable source): [Sales CRM – screens for backend check](https://www.figma.com/design/68vOfE8Kml756ttdwW56XT)
- Images of every screen, with the frame ids and how to re-export them: [docs/design/crm-screens](../design/crm-screens/README.md)

All names, numbers and figures on the screens are invented.

## Scope

Drawn, at 1440 × 900: Pipeline, Lead detail, WhatsApp inbox, AI inbox, Live call, My day, Enquiries and ad sources, Projects and materials, Settings for AI controls, Settings for team and channels, Reports.

Not drawn, and still to be designed: see [Not drawn yet](#not-drawn-yet).

## The frame around every screen

**Sidebar.** The workspace name at the top; nine items: Pipeline, Inbox, AI inbox, My day, Calls, Enquiries, Projects, Reports, Settings; the signed-in user at the bottom. Four items carry a count:

| Item | The count is |
|---|---|
| Inbox | Threads with messages this user has not read |
| AI inbox | Suggestions waiting for this user |
| My day | This user's tasks that are due today or overdue |
| Enquiries | Enquiries that need a person: an ad with no project, or a lead with no owner |

All four come from `GET /me/badges` and are replaced whenever `badges.changed` arrives on the stream. The browser never counts for itself.

**Top bar.** The screen title; one search box ("Search people, phones, calls") that calls `GET /search`; a bell that opens `GET /notifications`; the user's initials.

**Who sees what.** Every member sees Pipeline, Inbox, AI inbox, My day, Calls, Enquiries and Reports. Projects is read-only unless the user is a content editor or approver. In Settings, the team, the pipeline stages and the WhatsApp number are for admins, and the AI controls and follow-up rules for managers; other members can read them.

## Rules every screen follows

- **The server decides; the screen shows.** Counts, the AI state on a card, whether the WhatsApp window is open, which calls may start and how much of a limit is used all come from the server. None is worked out in the browser.
- **One live stream, no polling.** The app opens `GET /stream` once. A screen changes when a record comes back from a write or arrives on the stream, and at no other time.
- **Anything the AI produced is marked.** Every learned value carries its source ("Customer said", "AI inferred", "Confirmed on call"). Summaries, briefs, drafts and suggestions carry an AI label.
- **Nothing the AI drafts is sent until a person presses the button.** A draft reply, a proposed message and a proposed stage change are all suggestions until approved.
- **Text is shown as it was said.** Customer speech and agent lines mix Devanagari and Latin script. The mockups use Inter, which has no Devanagari letters, so the app needs a font that covers both.
- **Fonts are served by the app itself.** Including the Devanagari one. An earlier app's login page went blank whenever Google Fonts could not be reached.
- **The stream reconnects calmly.** Retries back off to at most 30 seconds, pause while the browser is offline, and the stream is rebuilt after a tab has been hidden for 5 minutes. Updates to the same record that arrive within 100 ms are applied once.
- **A review mode for managers.** The same screens with every control that writes or sends hidden, for auditing what the AI did without risk of acting.
- **Every list has four states.** Loading, empty (with what to do next), failed (with a retry), and loaded. A record that changed under an open form is reported with the server's current version, not overwritten.

**Label colours.** Six tones are used, and each means one thing everywhere:

| Tone | Means | Examples on the screens |
|---|---|---|
| Teal | Produced by, or waiting on, the AI | AI call due, Suggestion, AI inferred, Draft reply, From the AI |
| Green | Confirmed or completed | Customer said, Brochure read, Confirmed, Approved, Active |
| Blue | Information about state | Contacted, New lead, Confirmation sent, Queued, 1 unread |
| Amber | Needs a person | Needs approval, Ad not mapped, Requested, Delivery failed, Invited |
| Red | Failed or blocked | Brochure failed, Do not contact, 2 h overdue, Never, Rejected |
| Grey | Neutral | Unassigned, Template only, Already a lead, Paused till 20 Oct |

## 1. Pipeline

![Pipeline](../design/crm-screens/01-pipeline.png)

The salesperson's home screen: every open lead, in a column for its stage.

| Part | Shows | From |
|---|---|---|
| Filters | Project, owner (Me by default), tag, AI state | Query parameters of `GET /opportunities`; choices from `GET /projects`, `GET /users`, `GET /tags` |
| Summary | "23 open · 4 need you" | `GET /opportunities/counts` |
| Columns | One for each stage that is not an end stage, with its count. Booked and Lost are not columns | `GET /pipelines`, `GET /opportunities/counts` |
| Card | Name, or the phone number when no name is known; project and one or two known facts; up to two labels; a last line saying what happened most recently or what is next | `GET /opportunities`, one page per column |

A card's labels are the result of the last material sent, when there is one worth showing (Brochure read, Brochure failed, Confirmation sent), and the AI state. The server returns the AI state as a code and the app words it:

| Code | Shown as | Tone |
|---|---|---|
| `do_not_contact` | Do not contact | Red |
| `ad_not_mapped` | Ad not mapped | Amber |
| `unassigned` | Unassigned | Grey |
| `needs_approval` | Needs approval | Amber |
| `with_person` | With Anil | Grey |
| `paused` | Paused till 20 Oct | Grey |
| `ai_held` | AI held today | Grey |
| `ai_call_due` | AI call due, Post-visit call due | Teal |
| `followup_scheduled` | Follow-up Thu | Teal |
| `none` | No label | |

| Control | Calls |
|---|---|
| Open a card | Goes to Lead detail |
| Drag a card to another column | `POST /opportunities/{id}/stage`. Moving to Booked or Lost opens a dialog first, for the booking reference and unit or the lost reason |
| New enquiry | `POST /enquiries` |
| Import | `POST /files`, then `POST /enquiries/import` |

Rules: a number that wrote in before its project was known still has a card, in New, labelled "Ad not mapped". Cards move and relabel themselves as `opportunity.updated` arrives.

Gaps this screen exposed, all now in the plan: the menu counts, the search box, a lead without a project, and the server-computed AI state. Found while writing this spec: column counts needed their own route.

## 2. Lead detail

![Lead detail](../design/crm-screens/02-lead-detail.png)

Everything about one lead: what is known, what happened, and what should happen next.

| Part | Shows | From |
|---|---|---|
| Header | Name, stage, project, tags, phone, owner | `GET /opportunities/{id}` |
| What we know | Budget, configuration, purpose, timeline, objection, WhatsApp number; each with its source | `GET /contacts/{id}/profile` (the current observation for each field) |
| Enquiry | Source and campaign, when it was received, and the consent on record | The same profile response |
| Contact rules | Do not contact (on or off), whether the AI may work on this lead, contacts made today against the limit | The same profile response |
| Timeline | Suggestions, WhatsApp messages with their delivery times, calls with length, outcome and summary, stage changes with the reason, the enquiry. Tabs: All, Calls, WhatsApp, Notes, Changes | `GET /contacts/{id}/timeline`, with `kind=` for a tab |
| Brief | Four or five points written by the AI, with when it was written; dimmed when stale | `brief` in `GET /opportunities/{id}` |
| Next step | The next task or due call, when, and whether a person or the AI will do it | `GET /opportunities/{id}` |
| Visit | The current visit request or appointment, or "No visit yet" | `GET /opportunities/{id}` |
| Notes | Each note with its author and whether the AI may read it | `GET /notes?contact_id=` |

| Control | Calls |
|---|---|
| Move stage | `POST /opportunities/{id}/stage` |
| Send material | `GET /materials?sendable=true` to choose, then `POST /actions` with `send_material` |
| Start AI call | `GET /opportunities/{id}/call-options` to list the call types and say why any is unavailable, then `POST /opportunities/{id}/calls`; goes to Live call |
| Add or correct | `POST /contacts/{id}/observations` |
| Approve, Edit, Reject on a suggestion | `POST /suggestions/{id}/approve`, `/edit`, `/reject` |
| Open call | Goes to that call's page (`GET /conversations/{id}`) |
| Hold the AI | `PUT /opportunities/{id}/ai-dispatch`, with a reason and how long |
| Do not contact | `POST /contacts/{id}/suppression`; lifting it is for a manager |
| Add a visit request | `POST /appointments` |
| Add a note | `POST /notes`; hidden from the AI unless the author says otherwise |

Rules: "Start AI call" is never simply greyed out; it says why (do not contact, no published project, a call already in progress, today's limit reached, AI paused, outside working hours, no worker). A value the salesperson corrects replaces the AI's on screen, and the AI's stays in the history.

Gaps this screen exposed, all now in the plan: a place to keep the brief, routes for observations, notes and consent, the call-options check, and the booking reference and unit.

## 3. WhatsApp inbox

![WhatsApp inbox](../design/crm-screens/03-whatsapp-inbox.png)

Every WhatsApp thread, with the lead beside it and the AI's draft ready to send.

| Part | Shows | From |
|---|---|---|
| Thread list | Name or number, time and start of the last message; labels for the messaging window ("Open · 23 h left" or "Template only"), "No project", unread count, "Failed". Tabs: All, Unread, Mine | `GET /inbox/threads` |
| Thread header | Name, number, project, stage, and until when free replies are allowed | The inbox row and `GET /opportunities/{id}` |
| Messages | Incoming and outgoing; for an outgoing one, whether it was a template (and which), a material (and which version), and sent, delivered or read | `GET /contacts/{id}/messages` |
| Draft reply | The AI's proposed answer, what it is based on ("From price list v1, quotable until 15 Oct"), and Send, Edit, Discard | `GET /suggestions?kind=message_draft&contact_id=` |
| Composer | A text box, Template, Material, Send | `GET /whatsapp/templates`, `GET /materials?sendable=true` |
| Lead panel | Stage, owner, project, tags | `GET /opportunities/{id}` |
| Last message panel | What the classifier made of the last incoming message and how sure it was | `classification` and `classification_confidence` on the message |
| Today panel | Messages sent and calls made today against the limits | `GET /contacts/{id}/profile` |

| Control | Calls |
|---|---|
| Open a thread | `GET /contacts/{id}/messages`, then `POST /contacts/{id}/read` |
| Send (composer) | `POST /contacts/{id}/messages`, with a `client_message_id` made by the browser |
| Send, Edit, Discard (draft) | `POST /suggestions/{id}/approve`, `/edit`, `/reject` |
| Retry on a failed message | `POST /messages/{id}/retry` |
| Open lead | Goes to Lead detail |

Rules: when the window is shut the text box is disabled and only Template and Material can be used; the server refuses free text with `WINDOW_CLOSED` in any case. A draft exists only when the classifier was confident enough; under the floor (0.6 on the mockup) the panel says a person decides and offers no text. A new customer message replaces the draft, because the old one was written for the old context. A message shows as sent only when the server says so.

Gaps this screen exposed, all now in the plan: a thread with no project, the classifier's result on the message, lists of templates and sendable materials, and a home for the daily limits.

## 4. AI inbox

![AI inbox](../design/crm-screens/04-ai-inbox.png)

The queue where a person decides what the AI proposed.

| Part | Shows | From |
|---|---|---|
| Switches | Approve everything; Pause all AI activity | `GET /ai/switches` |
| Acceptance | "Accepted this week: 41 of 50", as a share | `GET /reports/ai` |
| Tabs | Waiting, Decided today, Went stale | `GET /suggestions` by status |
| Suggestion card | Kind, contact, time; the proposal; the reason; the customer's words it rests on, with the call and turn; Approve, Edit, Reject | `GET /suggestions` |
| Overdue card | A follow-up that did not run on time, how late it is, and Run now, Reschedule, Drop | The same list; the suggestion is marked `overdue` |
| Why this suggestion | For the selected card: what the AI considered, what it could not do and why, the run, and its cost | The suggestion's `considered` and `blocked`; `GET /agent-runs/{id}` |

| Control | Calls |
|---|---|
| Approve, Run now | `POST /suggestions/{id}/approve` |
| Edit, Reschedule | `POST /suggestions/{id}/edit`, with the changed action and a reason label |
| Reject, Drop | `POST /suggestions/{id}/reject`, with a reason label |
| Either switch | `PUT /ai/switches`; pausing asks for a reason |
| Open the full run | `GET /agent-runs/{id}` |

Rules: rejecting or editing shows one row of reason labels (Safety, Wrong context, Tone, Policy, Timing, Repetitive, Customer fatigue, Preference); one tap is enough and typing is optional. A suggestion that goes stale while it is on screen moves to "Went stale" and its buttons stop working; the server answers `SUGGESTION_STALE` regardless. A salesperson sees their own queue; a manager can see everyone's.

Gaps this screen exposed, all now in the plan: an owner for each suggestion, and the acceptance report. The mockup shows the cost of a run in rupees and the schema stores it in dollars; which to show is listed as open in the API spec.

## 5. Live call

![Live call](../design/crm-screens/05-live-call.png)

A call in progress, as the salesperson watching it sees it. The same layout, without the live parts, serves as the page for a finished call.

| Part | Shows | From |
|---|---|---|
| Header | "Live", who the call is with, the call type, a running clock, what the AI is doing now (listening, thinking, speaking), who started it | `GET /conversations/{id}`; `conversation.state` on the call's stream |
| Transcript | Each turn with its speaker; for the agent, whether the line was scripted or written by the model | `GET /conversations/{id}`, then `turn.completed` on `GET /conversations/{id}/stream` |
| Captured so far | What the customer has said that the CRM keeps, each with its source | `observation.recorded` on the call's stream |
| Promises and actions | Each thing the agent promised, its status, and what it becomes ("a task for Anil: confirm the time") | `action.updated` on the call's stream |
| This call | The facts version and until when its prices may be quoted, the script version and call type, the median reply time, and who is in control | `GET /conversations/{id}` |
| After the call | A placeholder until the summary and suggestions arrive | `conversation.ended`, then `suggestion.created` |

| Control | Calls |
|---|---|
| End call | `POST /conversations/{id}/end` |
| Take over | Later: `POST /conversations/{id}/takeover`. Shown but not working in the first version |
| Correct the outcome (finished call) | `PATCH /conversations/{id}` |
| Log a call I made myself (from the Calls list) | `POST /conversations` |

Rules: the screen only watches; if it is closed the call carries on. If the backend loses touch with the worker, the transcript stops and says so, and fills in when the worker sends what was missed.

Gaps this screen exposed, all now in the plan: ending a call from the screen, correcting an outcome, and logging a call made from a person's own phone.

## 6. My day

![My day](../design/crm-screens/06-my-day.png)

What this salesperson should do today, with the assistant beside it.

| Part | Shows | From |
|---|---|---|
| Daily plan | One line written by the AI each morning ("3 promises at risk · 1 brochure not delivered · 2 leads quiet for a week") and when it was written | `GET /me/plan` |
| Tasks | Title and contact, due time, one line of detail, and a label: From the AI, how overdue it is, or Delivery failed | `GET /tasks` (mine, open, due) |
| Visits | Confirmed visits with time and place; requested visits with the customer's preference and "Set time" | `GET /appointments` (mine, upcoming) |
| AI calls due | Leads with a call the AI should make, the call type and when it fell due | `GET /calls/due` |
| Assistant | A conversation: questions, answers with the leads they refer to, and a card for any change the assistant proposes | `GET /copilot/threads/{id}` |

| Control | Calls |
|---|---|
| Tick a task | `PATCH /tasks/{id}` |
| Set time | `POST /appointments/{id}/confirm` |
| Start | `POST /opportunities/{id}/calls` |
| Refresh | `POST /me/plan/refresh` |
| Ask the assistant | `POST /copilot/threads/{id}/messages`; the answer streams in |
| Confirm on a proposal card | `POST /actions` with the proposed action |
| Cancel on a proposal card | Nothing is sent |

Rules: the assistant never changes anything itself. A proposal card states exactly what will happen, including side effects ("Also sends the visit confirmation on WhatsApp"), and the server checks the action again when it is confirmed.

Gaps this screen exposed, all now in the plan: a place to keep the plan, the list of due AI calls, and notifications. Found while writing this spec: the plan needed routes to read and refresh it, and the assistant's conversation a route to reload it.

## 7. Enquiries and ad sources

![Enquiries and ad sources](../design/crm-screens/07-enquiries-and-ad-sources.png)

Where leads come in, and where an advertisement is matched to a project.

| Part | Shows | From |
|---|---|---|
| Tabs | Enquiries, Ad sources, Imports | |
| Enquiries table | Received, contact, source, project, and the result: New lead, Already a lead, Ad not mapped, Do not contact | `GET /enquiries` |
| Ad sources | Each advertisement, its project, and how many people and messages came from it. For one with no project: how many people are waiting, a project picker, Assign | `GET /ad-sources` |
| Last import | File name, totals (rows, created, updated, skipped), the first rows that were skipped or failed and why | `GET /imports`, `GET /imports/{id}` |

| Control | Calls |
|---|---|
| New enquiry | `POST /enquiries` |
| Import a file | `POST /files`, then `POST /enquiries/import` with the column mapping |
| Assign | `PATCH /ad-sources/{id}` |
| See every row | `GET /imports/{id}` |

Rules: an enquiry from someone on the do-not-contact list is listed, opens no lead, and does not lift the block. Assigning a project to an ad completes every enquiry that was waiting on it and sets the project on those leads.

Gaps this screen exposed, all now in the plan: a record of each import, and counts on each ad source.

## 8. Projects and materials

![Projects and materials](../design/crm-screens/08-projects-and-materials.png)

What the agent is allowed to say, and what may be sent.

| Part | Shows | From |
|---|---|---|
| Project list | Name, city, and Published with its version, or Draft | `GET /projects` |
| Header | Name, published version, who approved it and when | `GET /projects/{id}` |
| Price warning | "Prices stop being quoted after 15 Oct, in 3 days", when that date is near or past | Price freshness in `GET /projects/{id}` |
| Tabs | Facts, Prices, Materials, Call scripts, Versions | |
| Facts table | Each fact, whether the agent may say it (Yes, With a caveat, Sales team only, Never, Not known), and its source | The published version's document |
| Materials | Each material with Approved and its version, or Needs approval; who uploaded it; until when the copy held by WhatsApp is valid | `GET /materials?project_id=` |
| Versions | Each version with its status; for a draft, the number of problems and the first one; for a published one, how many test questions passed | `GET /projects/{id}`, `GET /project-versions/{id}` |

| Control | Calls |
|---|---|
| Add a project | `POST /projects` |
| New version | `POST /projects/{id}/versions` |
| Run checks | `POST /project-versions/{id}/validate` |
| Publish (on a draft that passes) | `POST /project-versions/{id}/publish`; approvers only |
| Reconfirm prices | `POST /project-versions/{id}/reconfirm`; approvers only |
| Upload a file | `POST /files`, then `POST /materials/{id}/versions` |
| Approve (on a material) | `POST /materials/{id}/approve`; approvers only |

Rules: a published version is never edited; a change is a new version. Reconfirming prices restarts the freshness period without creating a version. A draft with problems cannot be published.

Gaps this screen exposed, all now in the plan: a record of price reconfirmation, kept check results, routes for call scripts, and a general upload. Found while writing this spec: "Add a project" had no route, and a version could not be read back.

## 9. Settings: AI controls

![Settings, AI controls](../design/crm-screens/09-settings-ai-controls.png)

How far the AI may go without a person.

Settings has its own menu: Team, Pipeline, WhatsApp, AI controls, Follow-up rules, Tags, Working hours.

| Part | Shows | From |
|---|---|---|
| Switches | Approve everything ("nothing the AI proposes runs until a person approves it"); Pause all AI activity ("a call in progress is allowed to finish"), with a reason | `GET /ai/switches` |
| What the AI may do on its own | For each kind of action: Suggests, Applies and can be undone, Applies, or Always a person; with a note | `GET /autonomy-policies` |
| Limits per customer | Messages and calls a day; call attempts a day; unanswered calls before the AI is held; what happens after a person replies | `GET /tenants/current` |
| Follow-up rules | Each rule in a sentence: what starts it, what it suggests and after how long, and how late it may be before it is reviewed instead of run | `GET /followup-rules` |

| Control | Calls |
|---|---|
| Either switch | `PUT /ai/switches` |
| Change a setting in the table | `PUT /autonomy-policies` |
| Change a limit | `PATCH /tenants/current` |
| Add or change a rule | `POST /followup-rules`, `PATCH /followup-rules/{id}` |

Rules: "Send any other WhatsApp message" is fixed at Always a person and has no control. A setting cannot be raised for a kind of action until its acceptance rate has earned it. Every change on this screen shows who made it and when, from `GET /audit-events`.

Gaps this screen exposed, all now in the plan: routes for follow-up rules, named settings for limits and working hours, and a way to read who changed what.

## 10. Settings: team and channels

![Settings, team and channels](../design/crm-screens/10-settings-team-and-channels.png)

The people, the stages and the WhatsApp number. On the mockup three settings pages share one screen.

| Part | Shows | From |
|---|---|---|
| Team | Name, email, roles, and Active or Invited | `GET /users` |
| Pipeline | The workspace's own stage names, and the fixed category each counts as; the reasons offered when a lead is lost | `GET /pipelines`, `GET /lost-reasons` |
| WhatsApp | Number, provider and quality rating; each template with Approved, Waiting for Meta or Rejected | `GET /channel-accounts`, `GET /whatsapp/templates` |

| Control | Calls |
|---|---|
| Invite a person | `POST /users` |
| Change roles, disable, remove | `PATCH /users/{id}` |
| Rename, reorder or add a stage | `PUT /pipelines/{id}/stages` |
| Change the lost reasons | `PUT /lost-reasons` |
| Sync with Meta | `POST /whatsapp/templates/sync` |

Rules: a stage may be called anything, and its category is what rules and reports use ("Visit scheduled" counts as Appointment, "Booked" as Won). Credentials for the WhatsApp number are never shown.

Gaps this screen exposed, all now in the plan: one-time links for invitations and password resets, routes for the WhatsApp number and templates, and an editable list of lost reasons.

## 11. Reports

![Reports](../design/crm-screens/11-reports.png)

How the funnel is moving and whether the AI's suggestions are any good.

| Part | Shows | From |
|---|---|---|
| Filters | Project, period | |
| Four figures | New enquiries, with the change from the period before; share of leads first called within 10 minutes; brochures delivered out of sent; visits completed out of scheduled | `GET /reports/funnel`, `GET /reports/activity` |
| Funnel | Leads that reached each stage, as bars | `GET /reports/funnel` |
| AI suggestions | For each kind: proposed, accepted, edited or rejected; and the most common reasons for rejecting | `GET /reports/ai` |

Rules: simulated calls and messages are never counted. A salesperson sees their own leads; a manager sees the workspace.

Gaps this screen exposed, all now in the plan: the three report routes, and the time of first contact on a lead.

## Not drawn yet

Each of these is needed before the app is usable and none has a design. The backend routes they need exist in the API spec unless a row says otherwise.

| Missing | Notes |
|---|---|
| Sign in, accept an invitation, reset a password | Routes exist. Delivering the links by email does not |
| Dialogs opened from the screens above | New enquiry; import with column mapping; move stage (lost reason, booking reference and unit); send material; start AI call (call types and why one is unavailable); hold the AI; template picker; add or correct a known fact |
| Calls list, and the page for a finished call | The Calls menu item shows only the live call on the mockup. The list is `GET /conversations`; the finished-call page reuses the live layout |
| Contacts list | People without an open lead have nowhere to be found except search |
| Search results and the notifications panel | The box and the bell are drawn; what they open is not |
| The full agent run, and the replay of one contact's history | Linked from the AI inbox; for managers |
| Settings pages for follow-up rules, tags and working hours | In the settings menu; only a summary of rules is drawn |
| The Prices, Materials, Call scripts and Versions tabs of a project | Only Facts is drawn. A call-script editor is a larger piece of work on its own |
| Phone layouts | Salespeople will use this on a phone; nothing has been drawn narrower than 1440 |
| Taking over a live call by voice; listening to a recording | Both are later in the backend plan |

## Which screens can be built when

Following the phases in the [backend plan](crm-backend.md#development-phases):

| After phase | Screens that have what they need |
|---|---|
| 2. CRM core | Pipeline (without AI state), Lead detail (without calls, chat or brief), Enquiries (manual and import), Projects, Settings for team and pipeline |
| 3. Voice integration | Live call; calls on the lead's timeline |
| 4. Actions and WhatsApp | WhatsApp inbox (without drafts), ad sources, send material, Settings for WhatsApp |
| 5. Agent layer, first version | AI inbox, the lead brief, the two switches, AI state on cards |
| 6. Copilot, drafts and monitors | My day, draft replies, follow-up rules, Reports |

The plan proposes building no screens until phase 4 is done, and then the inbox and the lead's timeline first. That is still an open decision.

## Open points

| Point | Where it shows | Proposed |
|---|---|---|
| Web framework | Everywhere | Not chosen. The existing browser client is plain TypeScript on Vite |
| A third call type | "Post-visit call" appears on Pipeline, My day and AI controls, and the call script has two call types, `intro` and `follow-up` | Write the post-visit script before these labels can be real |
| Visit reminders | "Reminder Fri" on Pipeline and a `visit_reminder` template in Settings; the plan's first journey sends only a confirmation | Treat a reminder as a follow-up rule that suggests a template message |
| What "Approve everything" covers | AI controls lists "Write the call summary: Applies" while the switch is on | The summary and the brief are the AI's own notes and change nothing else, so they are written regardless; everything that changes a record or reaches a customer waits |
| Rupees or dollars for AI cost | "Why this suggestion" on the AI inbox | Dollars, until a conversion rate has a home in settings |
