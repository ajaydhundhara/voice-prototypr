"""The first journey, as actions taken through the API.

Each `step_*` method takes one step of the journey in docs/specs/crm-backend.md and keeps the
ids it learns. The checks live in the tests, so a later step can reuse earlier ones as
set-up. Request shapes follow docs/specs/crm-api.md; where the spec leaves a shape open, this
file is the first client of the route, and the two should be kept in step.
"""

import secrets
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from .api import Api, sign_in
from .backend import Member, create_workspace, hook_method, open_backend
from .core import check, field, find, iso, items_of
from .data import (
    BROCHURE_PDF,
    JOURNEY_START,
    MEENA,
    VISIT_AT,
    Person,
    playbook_document,
    project_document,
)
from .fakes import FakeClock, FakeDispatcher, FakeModel
from .voice import FakeVoiceWorker
from .whatsapp import FakeWhatsApp

ADMIN = "admin@example.test"
SALESPERSON = "anil@example.test"
MAX_JOB_ROUNDS = 20


class Journey:
    def __init__(self):
        self.clock = FakeClock(JOURNEY_START)
        self.dispatcher = FakeDispatcher()
        self.whatsapp = FakeWhatsApp()
        self.model = FakeModel()
        self.worker_secret = secrets.token_hex(16)
        self.customer: Person = MEENA
        self.ids: dict[str, str] = {}
        self.turns: dict[str, int] = {}
        self.workers: dict[str, FakeVoiceWorker] = {}
        self.backend = self.app = self._stack = None
        self.admin = self.anil = self.meta = None
        self.worker_service = None

    @classmethod
    @asynccontextmanager
    async def running(cls) -> AsyncIterator["Journey"]:
        journey = cls()
        async with AsyncExitStack() as stack:
            journey.backend = await stack.enter_async_context(
                open_backend(
                    clock=journey.clock,
                    dispatcher=journey.dispatcher,
                    whatsapp=journey.whatsapp,
                    model=journey.model,
                    worker_secret=journey.worker_secret,
                )
            )
            journey.app = journey.backend.app
            journey._stack = stack
            yield journey

    def _keep(self, api: Api) -> Api:
        self._stack.push_async_callback(api.aclose)
        return api

    async def settle(self) -> None:
        """Run background jobs until none are due, as the job worker would."""
        run_pending_jobs = hook_method(self.backend, "run_pending_jobs", "1.7")
        for _ in range(MAX_JOB_ROUNDS):
            if not await run_pending_jobs():
                return
        raise RuntimeError(f"background jobs were still being added after {MAX_JOB_ROUNDS} rounds")

    # Set-up: a workspace with an admin and a salesperson, Grandstand and its call script
    # published, the brochure approved, and, for steps that send, WhatsApp connected.

    async def setup(self, *, whatsapp: bool = False) -> None:
        passwords = {ADMIN: secrets.token_urlsafe(16), SALESPERSON: secrets.token_urlsafe(16)}
        workspace = await create_workspace(
            self.backend,
            name="ATS HomeKraft (journey test)",
            slug="journey-test",
            timezone="Asia/Kolkata",
            members=[
                Member(
                    ADMIN, "Test Admin", ("admin", "approver", "content_editor"), passwords[ADMIN]
                ),
                Member(SALESPERSON, "Anil Kumar", ("salesperson",), passwords[SALESPERSON]),
            ],
        )
        self.ids["salesperson"] = workspace.users[SALESPERSON]
        self.admin = self._keep(await sign_in(self.app, ADMIN, passwords[ADMIN]))
        self.anil = self._keep(await sign_in(self.app, SALESPERSON, passwords[SALESPERSON]))

        tenant = await self.admin.get("/v1/tenants/current")
        await self.admin.patch(
            "/v1/tenants/current",
            json={
                "expected_revision": field(tenant, "revision"),
                "settings": {"default_owner_user_id": self.ids["salesperson"]},
            },
        )
        await self._publish_grandstand()
        await self._approve_brochure()
        if whatsapp:
            await self._connect_whatsapp()

    async def _publish_grandstand(self) -> None:
        project = await self.admin.post(
            "/v1/projects", json={"name": "Grandstand", "slug": "grandstand", "city": "Gurugram"}
        )
        self.ids["project"] = str(field(project, "id"))
        version = await self.admin.post(
            f"/v1/projects/{self.ids['project']}/versions", json={"document": project_document()}
        )
        self.ids["project_version"] = str(field(version, "id"))
        await self._validate_and_publish(f"/v1/project-versions/{self.ids['project_version']}")

        playbook = await self.admin.post(
            "/v1/playbook-versions", json={"document": playbook_document()}
        )
        self.ids["playbook_version"] = str(field(playbook, "id"))
        await self._validate_and_publish(f"/v1/playbook-versions/{self.ids['playbook_version']}")

    async def _validate_and_publish(self, path: str) -> None:
        checked = await self.admin.post(f"{path}/validate")
        check(not field(checked, "check_results.problems"), f"{path} passes its checks")
        published = await self.admin.post(f"{path}/publish")
        check(field(published, "status") == "published", f"{path} published")

    async def _approve_brochure(self) -> None:
        upload = await self.admin.post(
            "/v1/files",
            files={"file": ("grandstand-brochure.pdf", BROCHURE_PDF, "application/pdf")},
            data={"purpose": "material"},
        )
        material = await self.admin.post(
            "/v1/materials",
            json={
                "project_id": self.ids["project"],
                "kind": "brochure",
                "title": "Grandstand brochure",
            },
        )
        self.ids["brochure"] = str(field(material, "id"))
        await self.admin.post(
            f"/v1/materials/{self.ids['brochure']}/versions", json={"file_id": field(upload, "id")}
        )
        await self.admin.post(f"/v1/materials/{self.ids['brochure']}/approve")

    async def _connect_whatsapp(self) -> None:
        wa = self.whatsapp
        await self.admin.post(
            "/v1/channel-accounts",
            json={
                "provider": "meta_cloud",
                "phone_number_id": wa.phone_number_id,
                "business_account_id": wa.business_account_id,
                "display_number": wa.display_number,
                "credentials": {"access_token": wa.access_token},
            },
        )
        self.meta = self._keep(Api(self.app, origin=None, idempotency=False))
        await wa.verify_webhook(self.meta)
        synced = items_of(await self.admin.post("/v1/whatsapp/templates/sync"))
        for name, used_for in (
            ("brochure_send", "brochure"),
            ("visit_confirmation", "visit_confirmation"),
        ):
            template = find(synced, f"the {name} template after a sync", name=name)
            await self.admin.patch(
                f"/v1/whatsapp/templates/{field(template, 'id')}",
                json={"used_for": used_for, "expected_revision": field(template, "revision")},
            )

    # Step 1: an enquiry becomes a contact and a lead in New, owned by the salesperson.

    async def step_1_enquiry(self) -> dict:
        created = await self.anil.post(
            "/v1/enquiries",
            json={
                "contact": {"display_name": self.customer.name, "phone": self.customer.phone},
                "project_id": self.ids["project"],
                "source": "meta_ad",
                "campaign": "Grandstand launch video",
                "consent": {
                    "channels": ["voice", "whatsapp"],
                    "purpose": "marketing",
                    "wording": "I agree to be contacted about Grandstand by phone and WhatsApp.",
                },
            },
        )
        self.ids["contact"] = str(field(created, "contact.id"))
        self.ids["opportunity"] = str(field(created, "opportunity.id"))
        return created

    # Steps 2 to 4: the introduction call.

    async def worker_online(self) -> None:
        """The voice worker's heartbeat, which tells the backend a call can be placed."""
        if self.worker_service is None:
            self.worker_service = self._keep(
                Api(
                    self.app,
                    origin=None,
                    idempotency=False,
                    headers={"authorization": f"Bearer {self.worker_secret}"},
                )
            )
        await self.worker_service.post(
            "/internal/v1/worker/heartbeat", json={"capacity": 1, "active_calls": 0}
        )

    async def start_call(self, purpose: str) -> tuple[FakeVoiceWorker, dict]:
        await self.worker_online()
        started = await self.anil.post(
            f"/v1/opportunities/{self.ids['opportunity']}/calls", json={"purpose": purpose}
        )
        conversation_id = str(field(started, "conversation.id"))
        dispatch = self.dispatcher.last()
        check(dispatch.conversation_id == conversation_id, "the dispatch naming the new call")
        worker = FakeVoiceWorker(self.app, dispatch, self.clock)
        self._stack.push_async_callback(worker.aclose)
        self.workers[purpose] = worker
        self.ids[f"{purpose}_call"] = conversation_id
        return worker, await worker.fetch_context()

    async def step_2_start_intro_call(self) -> dict:
        _, context = await self.start_call("intro")
        return context

    async def step_3_price_and_brochure(self) -> dict[str, int]:
        worker = self.workers["intro"]
        script = field(worker.context, "script")
        turns = {}
        await worker.agent(field(script, "opening"))
        turns["question"] = await worker.customer("हां बताइए। 3.5 BHK का price क्या है?")
        turns["price"] = await worker.agent(field(script, "answers.price"))
        await worker.customer("ठीक है, brochure WhatsApp पर भेज दीजिए।")
        await worker.agent("ज़रूर। क्या यही नंबर आपका WhatsApp नंबर है?")
        turns["number"] = await worker.customer("हां, यही नंबर WhatsApp पर है।")
        await worker.request_action(
            "send_material", {"kind": "brochure", "channel": "whatsapp"}, turn_seq=turns["number"]
        )
        await worker.request_action(
            "record_observation",
            {
                "field": "whatsapp_number",
                "value": self.customer.phone,
                "source": "customer_confirmed",
            },
            turn_seq=turns["number"],
        )
        self.turns = turns
        return turns

    async def step_4_end_intro_call(self) -> None:
        self._script_post_call()
        worker = self.workers["intro"]
        await worker.agent("धन्यवाद जी, brochure आपको WhatsApp पर मिल जाएगा।")
        await worker.end("BROCHURE_SENT")
        await self.settle()

    def _script_post_call(self) -> None:
        """What the post-call workflow's model says about the introduction call (phase 5)."""
        self.model.script(
            "post_call",
            {
                "summary": {
                    "wants": ["3.5 BHK"],
                    "questions": ["price of 3.5 BHK"],
                    "objections": [],
                    "commitments": ["brochure on WhatsApp"],
                    "next_step": "brochure follow-up call",
                },
                "text": "Asked the price of 3.5 BHK. Agreed to receive the brochure on WhatsApp.",
                "observations": [
                    {
                        "field": "bhk",
                        "value": "3.5",
                        "original_phrase": "3.5 BHK का price क्या है?",
                        "turn_seq": self.turns["question"],
                        "confidence": 0.9,
                    }
                ],
                "outcome_consistent": True,
                "suggestions": [
                    {
                        "kind": "followup_call",
                        "action": {
                            "type": "schedule_followup",
                            "arguments": {"purpose": "follow-up", "after_days": 2},
                        },
                        "reason": "She asked for the brochure; follow up once she has read it.",
                        "evidence_turn_seqs": [self.turns["number"]],
                        "considered": [],
                        "blocked": [],
                    }
                ],
            },
        )

    # Step 5: the brochure goes out on WhatsApp and its delivery is reported.

    async def step_5_brochure_delivery(self, final_status: str = "read") -> str:
        await self.settle()
        sent = self.whatsapp.sent_to(self.customer.phone, template="brochure_send")
        check(sent, "the brochure template sent to the customer's WhatsApp number")
        message_id = sent[-1].id
        statuses = ["sent", "delivered", "read"] if final_status == "read" else ["failed"]
        for status in statuses:
            self.clock.advance(minutes=1)
            error = 131026 if status == "failed" else 0
            await self.whatsapp.deliver(
                self.meta,
                self.whatsapp.status(
                    message_id,
                    status,
                    recipient=self.customer.phone,
                    at=self.clock.now(),
                    error=error,
                ),
            )
        await self.settle()
        return message_id

    # Step 7: the follow-up call, two days later.

    async def step_7_followup_call(self) -> dict:
        self.clock.advance(days=2)
        worker, context = await self.start_call("follow-up")
        await worker.agent(field(context, "script.opening"))
        objection = await worker.customer("हां देखा था, अच्छा लगा पर price थोड़ा high लग रहा है।")
        await worker.agent("समझ सकती हूं। क्या आप एक बार site visit करना चाहेंगी?")
        visit = await worker.customer("हां ठीक है, Sunday morning एक बार site देख लेते हैं।")
        await worker.request_action(
            "record_observation",
            {"field": "objection", "value": "price", "source": "customer_confirmed"},
            turn_seq=objection,
        )
        await worker.request_action(
            "request_visit",
            {"preferred_day": "Sunday", "preferred_window": "morning"},
            turn_seq=visit,
        )
        await worker.agent("Sunday morning नोट कर लिया है। Sales team exact timing confirm करेगी।")
        await worker.end("SITE_VISIT_REQUESTED")
        await self.settle()
        return context

    # Steps 8 and 9: the salesperson confirms the visit, and later marks it done.

    async def visit_request(self) -> dict:
        found = await self.anil.get(
            "/v1/appointments", params={"opportunity_id": self.ids["opportunity"]}
        )
        return find(
            items_of(found), "the visit request from the follow-up call", status="requested"
        )

    async def step_8_confirm_visit(self) -> dict:
        request = await self.visit_request()
        self.ids["appointment"] = str(field(request, "id"))
        confirmed = await self.anil.post(
            f"/v1/appointments/{self.ids['appointment']}/confirm",
            json={
                "scheduled_start": iso(VISIT_AT),
                "expected_revision": field(request, "revision"),
            },
        )
        await self.settle()
        return confirmed

    async def step_9_complete_visit(self) -> dict:
        self.clock.set(VISIT_AT.replace(hour=13))
        appointment = await self.anil.get(f"/v1/appointments/{self.ids['appointment']}")
        return await self.anil.post(
            f"/v1/appointments/{self.ids['appointment']}/complete",
            json={"result": "completed", "expected_revision": field(appointment, "revision")},
        )

    # Reading the lead back.

    async def opportunity(self) -> dict:
        return await self.anil.get(f"/v1/opportunities/{self.ids['opportunity']}")

    async def stage_category(self) -> str:
        return field(await self.opportunity(), "stage.category")

    async def timeline(self) -> list[dict]:
        return items_of(await self.anil.get(f"/v1/contacts/{self.ids['contact']}/timeline"))

    async def open_tasks(self) -> list[dict]:
        return items_of(
            await self.anil.get(
                "/v1/tasks", params={"opportunity_id": self.ids["opportunity"], "status": "open"}
            )
        )
