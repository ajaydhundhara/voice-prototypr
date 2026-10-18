"""The journey's test kit, tested on its own, so a failing journey step points at the backend."""

import hashlib
import hmac
import json
import re
from contextlib import asynccontextmanager
from datetime import date

import httpx
import pytest
import test_first_journey as journey_tests
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from journey import JourneyIncomplete, NotYetBuilt, RouteMissing, UnexpectedResponse, flow
from journey import backend as backend_module
from journey.api import Api
from journey.core import field, find, items_of, journey_step
from journey.data import (
    JOURNEY_START,
    MEENA,
    ROHAN,
    VISIT_AT,
    playbook_document,
    price_answer,
    project_document,
)
from journey.fakes import Dispatch, FakeClock, FakeModel
from journey.voice import FakeVoiceWorker
from journey.whatsapp import FakeWhatsApp, ad_referral

from policy_plane.loader import parse_project, parse_tenant


def stub_api() -> FastAPI:
    app = FastAPI()

    @app.get("/v1/things/{thing_id}")
    async def thing(thing_id: str, request: Request):
        if thing_id == "missing":
            return JSONResponse({"code": "NOT_FOUND", "message": "no such thing"}, status_code=404)
        return {"id": thing_id, "headers": dict(request.headers)}

    @app.post("/v1/things")
    async def create(request: Request):
        return {"headers": dict(request.headers)}

    @app.post("/v1/refusals")
    async def refuse():
        return JSONResponse({"code": "SUPPRESSED", "message": "do not contact"}, status_code=409)

    return app


async def test_a_missing_route_or_method_counts_as_not_built():
    api = Api(stub_api())
    with pytest.raises(RouteMissing):
        await api.get("/v1/nothing-here")
    with pytest.raises(RouteMissing):
        await api.delete("/v1/things/1")
    await api.aclose()


async def test_a_missing_record_is_an_unexpected_answer_not_a_missing_route():
    api = Api(stub_api())
    with pytest.raises(UnexpectedResponse) as raised:
        await api.get("/v1/things/missing")
    assert not isinstance(raised.value, RouteMissing)
    assert "NOT_FOUND" in str(raised.value)
    await api.aclose()


async def test_browser_writes_carry_the_origin_and_a_fresh_idempotency_key():
    browser, worker = Api(stub_api()), Api(stub_api(), origin=None, idempotency=False)
    first = field(await browser.post("/v1/things"), "headers")
    second = field(await browser.post("/v1/things"), "headers")
    assert first["origin"] == "https://crm.test"
    assert first["idempotency-key"] != second["idempotency-key"]
    read = field(await browser.get("/v1/things/1"), "headers")
    assert "idempotency-key" not in read
    plain = field(await worker.post("/v1/things"), "headers")
    assert "origin" not in plain and "idempotency-key" not in plain
    await browser.aclose()
    await worker.aclose()


async def test_refused_needs_the_named_error():
    api = Api(stub_api())
    assert (await api.refused("POST", "/v1/refusals", "SUPPRESSED"))["code"] == "SUPPRESSED"
    with pytest.raises(UnexpectedResponse):
        await api.refused("POST", "/v1/refusals", "WINDOW_CLOSED")
    with pytest.raises(NotYetBuilt):
        await api.refused("POST", "/v1/things", "SUPPRESSED")
    await api.aclose()


def test_response_helpers_report_missing_fields_as_not_built():
    record = {"stage": {"category": "new"}, "items": [{"kind": "a"}, {"kind": "b"}]}
    assert field(record, "stage.category") == "new"
    assert find(items_of(record), "b", kind="b") == {"kind": "b"}
    with pytest.raises(NotYetBuilt):
        field(record, "stage.name")
    with pytest.raises(NotYetBuilt):
        find(items_of(record), "c", kind="c")


async def test_the_fake_graph_api_needs_the_token_and_records_sends():
    wa = FakeWhatsApp()
    graph = httpx.AsyncClient(transport=wa.transport, base_url="https://graph.facebook.com/v21.0")
    message = {
        "messaging_product": "whatsapp",
        "to": "919000000001",
        "type": "template",
        "template": {"name": "brochure_send", "language": {"code": "en"}},
    }
    refused = await graph.post(f"/{wa.phone_number_id}/messages", json=message)
    assert refused.status_code == 401

    auth = {"authorization": f"Bearer {wa.access_token}"}
    sent = await graph.post(f"/{wa.phone_number_id}/messages", json=message, headers=auth)
    assert sent.status_code == 200
    message_id = sent.json()["messages"][0]["id"]
    assert [m.id for m in wa.sent_to(MEENA.phone, template="brochure_send")] == [message_id]

    templates = await graph.get(f"/{wa.business_account_id}/message_templates", headers=auth)
    assert {t["name"] for t in templates.json()["data"]} == {"brochure_send", "visit_confirmation"}
    media = await graph.post(
        f"/{wa.phone_number_id}/media", files={"file": ("b.pdf", b"%PDF")}, headers=auth
    )
    assert media.json()["id"] in wa.uploads
    with pytest.raises(RuntimeError):
        await httpx.AsyncClient(transport=wa.transport).get("https://example.com/")
    await graph.aclose()


def test_webhooks_are_shaped_and_signed_as_meta_sends_them():
    wa = FakeWhatsApp()
    referral = ad_referral(ad_id="120000000000001", headline="h", body="b")
    payload = wa.incoming_text(
        sender=ROHAN.phone, name=ROHAN.name, text="Hi", at=JOURNEY_START, referral=referral
    )
    value = payload["entry"][0]["changes"][0]["value"]
    assert payload["object"] == "whatsapp_business_account"
    assert value["metadata"]["phone_number_id"] == wa.phone_number_id
    assert value["messages"][0]["from"] == "919000000002"
    assert value["messages"][0]["referral"]["source_id"] == "120000000000001"

    failed = wa.status("wamid.x", "failed", recipient=MEENA.phone, at=JOURNEY_START, error=131026)
    report = failed["entry"][0]["changes"][0]["value"]["statuses"][0]
    assert report["status"] == "failed" and report["errors"][0]["code"] == 131026

    raw = json.dumps(payload).encode()
    expected = hmac.new(wa.app_secret.encode(), raw, hashlib.sha256).hexdigest()
    assert wa.signature(raw) == f"sha256={expected}"


def worker_stub() -> tuple[FastAPI, list]:
    app, seen = FastAPI(), []
    base = "/internal/v1/conversations/{cid}"

    @app.get(base + "/context")
    async def context(cid: str, request: Request):
        seen.append(("context", request.headers.get("authorization")))
        return {"ownership_epoch": 3, "script": {}}

    @app.post(base + "/events")
    async def events(cid: str, body: dict):
        seen.append(("events", body))
        return {"stored_through": body["events"][-1]["seq"]}

    @app.post(base + "/actions", status_code=202)
    async def actions(cid: str, body: dict):
        seen.append(("actions", body))
        return {"id": "action-1", "status": "requested"}

    @app.post(base + "/end")
    async def end(cid: str, body: dict):
        seen.append(("end", body))
        return {"status": "ended"}

    return app, seen


async def test_the_fake_worker_numbers_turns_and_keeps_action_keys_stable():
    app, seen = worker_stub()
    clock = FakeClock(JOURNEY_START)
    worker = FakeVoiceWorker(app, Dispatch("call-1", "conversation-token", {}), clock, batch_size=2)
    await worker.fetch_context()
    await worker.agent("opening")
    await worker.customer("question")
    await worker.agent("answer")
    await worker.request_action("send_material", {"kind": "brochure"}, turn_seq=3)
    await worker.request_action("send_material", {"kind": "brochure"}, turn_seq=3)
    resent = await worker.resend_last_batch()
    await worker.end("BROCHURE_SENT")

    assert seen[0] == ("context", "Bearer conversation-token")
    batches = [body for kind, body in seen if kind == "events"]
    assert [[e["seq"] for e in b["events"]] for b in batches] == [[1, 2], [3], [3]]
    assert batches[0]["events"][0]["payload"]["speaker"] == "agent"
    assert resent == {"stored_through": 3}
    keys = [body["idempotency_key"] for kind, body in seen if kind == "actions"]
    assert keys == ["call-1:3:send_material"] * 2
    assert {body["ownership_epoch"] for kind, body in seen if kind == "actions"} == {3}
    end = next(body for kind, body in seen if kind == "end")
    assert end["last_seq"] == 3 and end["duration_seconds"] > 0
    await worker.aclose()


async def test_the_fake_model_answers_as_scripted_then_with_its_default():
    model = FakeModel()
    model.script("post_call", {"text": "scripted"})
    assert (await model.run("post_call", input={})).output["text"] == "scripted"
    assert (await model.run("post_call", input={})).output["text"] == ""
    with pytest.raises(LookupError):
        await model.run("unknown_agent", input={})


def test_the_clock_only_moves_forward():
    clock = FakeClock(JOURNEY_START)
    assert clock.advance(days=2) > JOURNEY_START
    with pytest.raises(ValueError):
        clock.set(JOURNEY_START)


def test_the_grandstand_files_import_as_json_and_price_on_the_journey_dates():
    tenant = parse_tenant(playbook_document())
    parse_project(project_document(), tenant)
    assert JOURNEY_START.weekday() == 0 and VISIT_AT.weekday() == 6
    assert price_answer(JOURNEY_START.date()) == tenant.call_script.answers["price"]
    assert price_answer(date(2026, 10, 17)) == tenant.caveats["stale-price"]


def test_the_synthetic_numbers_are_indian_mobile_numbers():
    for person in (MEENA, ROHAN):
        assert re.fullmatch(r"\+91[6-9]\d{9}", person.phone)


def test_only_the_missing_backend_counts_as_not_built(monkeypatch):
    def missing(name: str):
        def raise_it(module: str):
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)

        return raise_it

    monkeypatch.setattr(backend_module.importlib, "import_module", missing("crm"))
    with pytest.raises(NotYetBuilt):
        backend_module._testing_module()
    monkeypatch.setattr(backend_module.importlib, "import_module", missing("sqlalchemy"))
    with pytest.raises(ModuleNotFoundError):
        backend_module._testing_module()


def test_the_journey_mark_expects_only_unfinished_work():
    mark = journey_step(phase=2).mark
    assert mark.name == "xfail"
    assert mark.kwargs["strict"] is True and mark.kwargs["raises"] is JourneyIncomplete


class EmptyBackend:
    """What the journey meets once the backend exists but has no routes yet."""

    def __init__(self):
        self.app = FastAPI()

    async def create_workspace(self, *, members, **details):
        return {"id": "workspace-1", "users": {m.email: f"user-{i}" for i, m in enumerate(members)}}

    async def run_pending_jobs(self):
        return 0


@asynccontextmanager
async def empty_backend(**fakes):
    yield EmptyBackend()


async def test_every_journey_step_stops_at_a_missing_route_on_an_empty_backend(monkeypatch):
    monkeypatch.setattr(flow, "open_backend", empty_backend)
    steps = [test for name, test in vars(journey_tests).items() if name.startswith("test_")]
    assert len(steps) == 13
    for step in steps:
        with pytest.raises(RouteMissing):
            await step()
