"""The first journey in docs/specs/crm-backend.md, through the CRM's HTTP API.

Each step is expected to fail until the phase that builds it (docs/specs/crm-build-plan.md),
and only by stopping at something not built yet; any other error fails the run. The terminal
summary after a run lists where each unfinished step stopped. Remove a step's mark in the
task that makes it pass.

Each test starts from an empty backend and replays the earlier steps it needs.
"""

from journey import Journey, check, field, find, items_of, journey_step
from journey.data import JOURNEY_START, MEENA, ROHAN, price_answer, standard_opening
from journey.whatsapp import ad_referral


async def intro_call_done(j: Journey) -> None:
    await j.step_1_enquiry()
    await j.step_2_start_intro_call()
    await j.step_3_price_and_brochure()
    await j.step_4_end_intro_call()


@journey_step(phase=2)
async def test_step_1_an_enquiry_becomes_a_lead_owned_by_the_salesperson():
    async with Journey.running() as j:
        await j.setup()
        created = await j.step_1_enquiry()

        check(field(created, "result") == "new_lead", "the enquiry reported as a new lead")
        lead = await j.opportunity()
        check(field(lead, "stage.category") == "new", "the lead in the New stage")
        check(field(lead, "project.id") == j.ids["project"], "the lead on Grandstand")
        check(
            field(lead, "owner.id") == j.ids["salesperson"],
            "the lead owned by the workspace's default owner",
        )
        for query in (MEENA.name.split()[0], "9000000001"):
            found = items_of(await j.anil.get("/v1/contacts", params={"q": query}))
            find(found, f"the contact found by searching {query!r}", id=j.ids["contact"])


@journey_step(phase=3)
async def test_step_2_the_intro_call_knows_where_the_enquiry_came_from():
    async with Journey.running() as j:
        await j.setup()
        await j.step_1_enquiry()
        await j.worker_online()
        options = await j.anil.get(f"/v1/opportunities/{j.ids['opportunity']}/call-options")
        find(items_of(field(options, "allowed")), "the introduction call allowed", purpose="intro")

        context = await j.step_2_start_intro_call()

        check(field(context, "purpose") == "intro", "the call compiled as an introduction")
        check(
            field(context, "versions.project_version_id") == j.ids["project_version"]
            and field(context, "versions.playbook_version_id") == j.ids["playbook_version"],
            "the call pinned to the published project and call-script versions",
        )
        check(
            field(context, "script.opening") == standard_opening("intro", j.clock.now()),
            "the introduction opening, compiled as the worker compiles it today",
        )
        source = field(context, "lead.enquiry_source")
        check(
            source and source in field(context, "script.instructions"),
            "where the enquiry came from, in the agent's instructions",
        )


@journey_step(phase=3)
async def test_step_3_the_price_comes_from_the_published_price_list():
    async with Journey.running() as j:
        await j.setup()
        await j.step_1_enquiry()
        await j.step_2_start_intro_call()
        turns = await j.step_3_price_and_brochure()

        expected = price_answer(JOURNEY_START.date())
        check(
            field(j.workers["intro"].context, "script.answers.price") == expected,
            "the price line compiled from the published price list",
        )
        worker = j.workers["intro"]
        again = await worker.resend_last_batch()
        check(
            field(again, "stored_through") == worker.seq,
            "a batch sent twice acknowledged as already stored",
        )
        call = await j.anil.get(f"/v1/conversations/{j.ids['intro_call']}")
        stored = items_of(field(call, "turns"))
        check(
            [field(turn, "seq") for turn in stored] == list(range(1, worker.seq + 1)),
            "every turn stored once, in order",
        )
        price_turn = find(stored, "the price turn", seq=turns["price"])
        check(field(price_turn, "text") == expected, "the price as the agent said it")
        actions = items_of(field(call, "actions"))
        find(actions, "the promised brochure recorded as an action", type="send_material")
        find(actions, "the confirmed WhatsApp number recorded", type="record_observation")


@journey_step(phase=3)
async def test_step_4_the_ended_call_moves_the_lead_to_contacted():
    async with Journey.running() as j:
        await j.setup()
        await intro_call_done(j)

        lead = await j.opportunity()
        check(field(lead, "stage.category") == "contacted", "the lead moved to Contacted")
        check(field(lead, "first_contacted_at"), "the time of first contact recorded")
        call = await j.anil.get(f"/v1/conversations/{j.ids['intro_call']}")
        check(
            field(call, "status") == "ended" and field(call, "outcome") == "BROCHURE_SENT",
            "the call ended with the outcome the worker reported",
        )
        ended = find(
            await j.timeline(), "the call on the lead's timeline", type="conversation.ended"
        )
        check(field(ended, "summary.outcome") == "BROCHURE_SENT", "the outcome on the timeline")


@journey_step(phase=4)
async def test_step_5_the_brochure_arrives_and_its_delivery_shows():
    async with Journey.running() as j:
        await j.setup(whatsapp=True)
        await intro_call_done(j)
        message_id = await j.step_5_brochure_delivery("read")

        thread = items_of(await j.anil.get(f"/v1/contacts/{j.ids['contact']}/messages"))
        brochure = find(thread, "the brochure on the thread", provider_message_id=message_id)
        check(field(brochure, "status") == "read", "the brochure marked read")
        check(
            all(field(brochure, name) for name in ("sent_at", "delivered_at", "read_at")),
            "the times it was sent, delivered and read",
        )
        kinds = [str(field(item, "type")) for item in await j.timeline()]
        check(
            any(kind.startswith("message.") for kind in kinds),
            "the message and its delivery on the lead's timeline",
        )


@journey_step(phase=4)
async def test_step_5_a_failed_brochure_gives_the_owner_a_task():
    async with Journey.running() as j:
        await j.setup(whatsapp=True)
        await intro_call_done(j)
        await j.step_5_brochure_delivery("failed")

        task = find(await j.open_tasks(), "a task for the failed delivery", type="failed_delivery")
        check(
            field(task, "assignee_user_id") == j.ids["salesperson"],
            "the task given to the lead's owner",
        )


@journey_step(phase=5)
async def test_step_6_the_post_call_record_appears():
    async with Journey.running() as j:
        await j.setup(whatsapp=True)
        await intro_call_done(j)

        call = await j.anil.get(f"/v1/conversations/{j.ids['intro_call']}")
        check(field(call, "summary.text"), "a written summary of the call")
        profile = await j.anil.get(f"/v1/contacts/{j.ids['contact']}/profile")
        bhk = find(items_of(field(profile, "observations")), "the BHK preference", field="bhk")
        check(
            field(bhk, "source") == "ai_inferred" and field(bhk, "turn_id"),
            "the preference marked as AI inferred, pointing at the turn behind it",
        )
        pending = items_of(
            await j.anil.get(
                "/v1/suggestions", params={"contact_id": j.ids["contact"], "status": "pending"}
            )
        )
        followup = find(pending, "a suggested follow-up call", kind="followup_call")
        check(field(followup, "evidence"), "the suggestion's evidence")


@journey_step(phase=5)
async def test_step_7_the_followup_call_remembers_and_a_visit_is_requested():
    async with Journey.running() as j:
        await j.setup(whatsapp=True)
        await intro_call_done(j)
        await j.step_5_brochure_delivery("read")
        context = await j.step_7_followup_call()

        materials = items_of(field(context, "lead.materials"))
        brochure = find(materials, "the brochure in the call's context", kind="brochure")
        check(field(brochure, "status") == "read", "the follow-up call knowing it was read")
        check(field(context, "lead.last_summary"), "the follow-up call knowing what was asked")
        request = await j.visit_request()
        check(
            field(request, "preferred_day") == "Sunday"
            and field(request, "preferred_window") == "morning",
            "the visit request with the customer's preference",
        )
        find(await j.open_tasks(), "a task to confirm the visit time", type="confirm_visit")


async def visit_requested(j: Journey) -> None:
    await intro_call_done(j)
    await j.step_5_brochure_delivery("read")
    await j.step_7_followup_call()


@journey_step(phase=4)
async def test_step_8_confirming_the_visit_schedules_it_and_tells_the_customer():
    async with Journey.running() as j:
        await j.setup(whatsapp=True)
        await visit_requested(j)
        await j.step_8_confirm_visit()

        check(await j.stage_category() == "appointment", "the lead moved to Visit scheduled")
        check(
            j.whatsapp.sent_to(MEENA.phone, template="visit_confirmation"),
            "the visit confirmation sent on WhatsApp",
        )


@journey_step(phase=4)
async def test_step_9_completing_the_visit_moves_the_lead_to_visited():
    async with Journey.running() as j:
        await j.setup(whatsapp=True)
        await visit_requested(j)
        await j.step_8_confirm_visit()
        done = await j.step_9_complete_visit()

        check(field(done, "status") == "completed", "the visit marked completed")
        check(await j.stage_category() == "visited", "the lead moved to Visited")


@journey_step(phase=4)
async def test_step_10_an_opt_out_blocks_later_messages_and_calls():
    async with Journey.running() as j:
        await j.setup(whatsapp=True)
        await intro_call_done(j)
        await j.step_5_brochure_delivery("read")
        stop = j.whatsapp.incoming_text(
            sender=MEENA.phone, name=MEENA.name, text="STOP", at=j.clock.now()
        )
        await j.whatsapp.deliver(j.meta, stop)
        await j.settle()
        sent_before = len(j.whatsapp.sent)

        await j.anil.refused(
            "POST",
            f"/v1/contacts/{j.ids['contact']}/messages",
            "SUPPRESSED",
            json={"kind": "text", "body": "Just checking in.", "client_message_id": "after-stop"},
        )
        await j.worker_online()
        options = await j.anil.get(f"/v1/opportunities/{j.ids['opportunity']}/call-options")
        check(
            field(options, "blocked_for_all.code") == "SUPPRESSED",
            "every call type blocked by the opt-out",
        )
        await j.anil.refused(
            "POST",
            f"/v1/opportunities/{j.ids['opportunity']}/calls",
            "SUPPRESSED",
            json={"purpose": "follow-up"},
        )
        await j.settle()
        check(len(j.whatsapp.sent) == sent_before, "nothing more sent after the opt-out")


@journey_step(phase=4)
async def test_step_10_a_failed_brochure_changes_how_the_next_call_opens():
    """The follow-up call's usual opening says the brochure was shared. Whether a failed
    delivery changes that opening or the type of call offered is decided in task 4.6; adjust
    this test to match."""
    async with Journey.running() as j:
        await j.setup(whatsapp=True)
        await intro_call_done(j)
        await j.step_5_brochure_delivery("failed")
        j.clock.advance(days=2)
        _, context = await j.start_call("follow-up")

        materials = items_of(field(context, "lead.materials"))
        brochure = find(materials, "the brochure in the call's context", kind="brochure")
        check(field(brochure, "status") == "failed", "the next call knowing it did not arrive")
        check(
            field(context, "script.opening") != standard_opening("follow-up", j.clock.now()),
            "an opening that does not claim the brochure was shared",
        )


@journey_step(phase=4)
async def test_an_ad_click_starts_a_lead_that_waits_for_its_project():
    async with Journey.running() as j:
        await j.setup(whatsapp=True)
        referral = ad_referral(
            ad_id="120000000000001", headline="Grandstand, Sector 99A", body="3.5 and 4.5 BHK"
        )
        first = j.whatsapp.incoming_text(
            sender=ROHAN.phone,
            name=ROHAN.name,
            text="Hi, I saw your ad",
            at=j.clock.now(),
            referral=referral,
        )
        await j.whatsapp.deliver(j.meta, first)
        await j.settle()

        enquiries = items_of(await j.anil.get("/v1/enquiries"))
        find(enquiries, "the enquiry from the ad, waiting for a project", result="ad_not_mapped")
        waiting = items_of(
            await j.anil.get("/v1/opportunities", params={"ai_state": "ad_not_mapped"})
        )
        lead = find(waiting, "the lead labelled Ad not mapped", contact__display_name=ROHAN.name)
        check(field(lead, "project") is None, "the lead with no project yet")

        ads = items_of(await j.admin.get("/v1/ad-sources"))
        ad = find(ads, "the ad listed for someone to assign", provider_ad_id=referral["source_id"])
        await j.admin.patch(
            f"/v1/ad-sources/{field(ad, 'id')}",
            json={"project_id": j.ids["project"], "expected_revision": field(ad, "revision")},
        )
        await j.settle()
        lead = await j.anil.get(f"/v1/opportunities/{field(lead, 'id')}")
        check(field(lead, "project.id") == j.ids["project"], "the lead given the ad's project")
        check(field(lead, "ai_state.code") != "ad_not_mapped", "the label gone once mapped")

        await j.anil.post(
            f"/v1/contacts/{field(lead, 'contact.id')}/messages",
            json={
                "kind": "text",
                "body": "Namaste! Grandstand ke baare mein bataun?",
                "client_message_id": "first-reply",
            },
        )
        await j.settle()
        replies = [m for m in j.whatsapp.sent_to(ROHAN.phone) if m.type == "text"]
        check(replies, "a free-text reply, allowed while the messaging window is open")
