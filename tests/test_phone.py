"""Phone calls: settings, the API's internal phone routes, LiveKit setup, and the worker's
phone helpers. No LiveKit, Twilio, or network access; their clients are replaced by fakes."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from livekit import rtc

from voice_plane import api as voice_api
from voice_plane import phone, worker
from voice_plane.api import create_app
from voice_plane.control import LiveRooms, Sessions

LIVE = {
    "voice_mode": "live",
    "livekit_url": "wss://example.livekit.cloud",
    "livekit_api_key": "key",
    "livekit_api_secret": "secret",
    "gemma_url": "http://127.0.0.1:8081/v1/chat/completions",
    "gemma_health_url": "http://127.0.0.1:8081/health",
    "gemma_model": "gemma",
    "llm_url": "https://llm.example/v1/chat/completions",
    "llm_health_url": "https://llm.example/v1/models",
    "llm_api_key": "key",
    "llm_model": "model",
    "qwen_url": "http://127.0.0.1:8881/v1/audio/speech/stream",
    "qwen_health_url": "http://127.0.0.1:8881/health",
    "qwen_model": "qwen",
    "qwen_voice": "voice",
}
TESTER = "+919876543210"
STRANGER = "+919999999999"


@pytest.fixture
def phone_settings(settings):
    settings.phone_number = "+14155550100"
    settings.phone_allowed_numbers = f"{TESTER}, +14155550199"
    return settings


class FakeRooms:
    def __init__(self):
        self.dialled, self.deleted = [], []

    async def dial(self, session, number):
        self.dialled.append((session.room, number, session.call))

    async def delete(self, session):
        self.deleted.append(session.room)

    async def close(self):
        pass


def internal_client(app, headers=None):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://127.0.0.1:8000",
        headers=headers or {},
    )


def secret(settings):
    return {"Authorization": "Bearer " + settings.internal_secret}


def test_phone_settings_require_e164_numbers(phone_settings):
    assert phone_settings.missing() == []
    assert phone_settings.phone_allowed() == {TESTER, "+14155550199"}
    phone_settings.phone_number = "4155550100"
    phone_settings.phone_allowed_numbers = f"{TESTER},98765 43210"
    phone_settings.twilio_termination_uri = "example.pstn.twilio.com"  # no credentials
    problems = " ".join(phone_settings.missing())
    assert "phone_number" in problems and "phone_allowed_numbers" in problems
    assert "twilio_termination_uri" in problems


async def test_an_allowed_inbound_caller_claims_the_one_session(phone_settings):
    phone_settings.phone_inbound_call = "intro"
    rooms = FakeRooms()
    app = create_app(phone_settings, rooms=rooms)
    room = "inbound-_+919876543210_AbC123"
    async with app.router.lifespan_context(app), internal_client(app) as client:
        call = {"room": room, "caller": TESTER}
        assert (await client.post("/internal/phone/inbound", json=call)).status_code == 403
        headers = secret(phone_settings)
        stranger = {"room": room, "caller": STRANGER}
        refused = await client.post("/internal/phone/inbound", json=stranger, headers=headers)
        assert refused.status_code == 403
        assert app.state.sessions.current is None

        claimed = await client.post("/internal/phone/inbound", json=call, headers=headers)
        assert claimed.status_code == 201 and claimed.json()["call"] == "intro"
        r = app.state.sessions.current
        assert (r.channel, r.room, r.joined) == ("inbound", room, True)
        # One call at a time, whether it comes from a phone or the browser page.
        busy = await client.post("/internal/phone/inbound", json=call, headers=headers)
        assert busy.status_code == 409

        # The worker reports the end; deleting the call's room hangs up the phone.
        ended = await client.post(
            f"/internal/sessions/{r.id}", json={"ended": True}, headers=headers
        )
        assert ended.status_code == 200
        assert rooms.deleted == [room] and app.state.sessions.current is None


async def test_dialling_is_internal_and_limited_to_allowed_numbers(phone_settings, monkeypatch):
    async def all_ready(settings, client):
        return {"gemma": "ready", "qwen": "ready", "llm": "ready"}

    monkeypatch.setattr(voice_api, "dependencies", all_ready)
    headers = secret(phone_settings)
    fake = create_app(phone_settings)
    async with fake.router.lifespan_context(fake), internal_client(fake) as client:
        dial = {"number": TESTER}
        refused = await client.post("/internal/phone/dial", json=dial, headers=headers)
        assert refused.status_code == 503  # fake mode places no calls

    live = phone_settings.model_copy(update=LIVE)
    rooms = FakeRooms()
    app = create_app(live, rooms=rooms)
    async with app.router.lifespan_context(app), internal_client(app) as client:
        await client.post("/internal/worker", json={"ready": True}, headers=headers)
        dial = {"number": TESTER, "call": "follow-up"}
        assert (await client.post("/internal/phone/dial", json=dial)).status_code == 403
        # Never through the public tunnel, even with the secret.
        tunneled = {**headers, "cf-connecting-ip": "203.0.113.7"}
        assert (
            await client.post("/internal/phone/dial", json=dial, headers=tunneled)
        ).status_code == 404
        stranger = {"number": STRANGER}
        assert (
            await client.post("/internal/phone/dial", json=stranger, headers=headers)
        ).status_code == 403
        malformed = {"number": TESTER + "\n"}
        assert (
            await client.post("/internal/phone/dial", json=malformed, headers=headers)
        ).status_code == 422
        assert rooms.dialled == []

        placed = await client.post("/internal/phone/dial", json=dial, headers=headers)
        assert placed.status_code == 201
        sid = placed.json()["id"]
        assert rooms.dialled == [("phone-" + sid, TESTER, "follow-up")]
        assert app.state.sessions.current.channel == "outbound"


async def test_a_phone_call_lives_on_the_worker_heartbeat_alone(settings):
    now = [100.0]
    sessions = Sessions(settings, clock=lambda: now[0])
    r = await sessions.reserve("phone", channel="outbound")
    assert r.room == "phone-" + r.id
    now[0] = 129.9
    assert not sessions.expired(r)  # waiting for the worker
    r.worker_seen = 129.9
    now[0] = 144.8  # no browser heartbeat ever arrives; the worker's is enough
    assert not sessions.expired(r)
    now[0] = 144.9
    assert sessions.expired(r)


class FakeSip:
    def __init__(self, outbound=()):
        self.calls = []
        self.outbound = list(outbound)

    def __getattr__(self, name):
        async def record(request, **_):
            self.calls.append((name, request))
            if name == "list_inbound_trunk":
                return SimpleNamespace(
                    items=[SimpleNamespace(name=phone.INBOUND_TRUNK, sip_trunk_id="ST_old_in")]
                )
            if name == "list_outbound_trunk":
                return SimpleNamespace(items=self.outbound)
            if name == "list_dispatch_rule":
                return SimpleNamespace(
                    items=[
                        SimpleNamespace(name=phone.DISPATCH_RULE, sip_dispatch_rule_id="SDR_old"),
                        SimpleNamespace(name="someone-else", sip_dispatch_rule_id="SDR_keep"),
                    ]
                )
            return SimpleNamespace(sip_trunk_id="ST_new", sip_dispatch_rule_id="SDR_new")

        return record


async def test_setup_replaces_its_own_trunks_and_routes_calls_to_the_worker(phone_settings):
    sip = FakeSip()
    done = await phone.setup(phone_settings, SimpleNamespace(sip=sip))
    calls = dict((name, request) for name, request in sip.calls if name.startswith("create"))
    deleted = [request for name, request in sip.calls if name.startswith("delete")]
    assert [d.sip_dispatch_rule_id for d in deleted[:1]] == ["SDR_old"]
    assert [d.sip_trunk_id for d in deleted[1:]] == ["ST_old_in"]

    trunk = calls["create_inbound_trunk"].trunk
    assert list(trunk.numbers) == ["+14155550100"]
    assert sorted(trunk.allowed_numbers) == sorted(phone_settings.phone_allowed())
    rule = calls["create_dispatch_rule"]
    assert list(rule.trunk_ids) == ["ST_new"]
    assert rule.rule.dispatch_rule_individual.room_prefix == phone.INBOUND_PREFIX
    assert [a.agent_name for a in rule.room_config.agents] == [phone.AGENT_NAME]
    # Without a termination URI only incoming calls are set up.
    assert "create_outbound_trunk" not in calls
    assert "outbound trunk skipped" in done[-1]

    phone_settings.twilio_termination_uri = "voice-test.pstn.twilio.com"
    phone_settings.twilio_sip_username, phone_settings.twilio_sip_password = "lk", "pw"
    sip = FakeSip()
    await phone.setup(phone_settings, SimpleNamespace(sip=sip))
    out = next(r for n, r in sip.calls if n == "create_outbound_trunk").trunk
    assert (out.address, list(out.numbers)) == ("voice-test.pstn.twilio.com", ["+14155550100"])
    assert (out.auth_username, out.auth_password) == ("lk", "pw")


def test_setup_names_what_is_missing(settings):
    problems = phone.setup_problems(settings)
    assert "phone_number" in problems and "livekit_url" in problems
    assert any(p.startswith("phone_allowed_numbers") for p in problems)


async def test_live_rooms_dial_rings_the_number_into_the_workers_room(settings):
    rooms = LiveRooms.__new__(LiveRooms)
    sip = FakeSip(outbound=[SimpleNamespace(name=phone.OUTBOUND_TRUNK, sip_trunk_id="ST_out")])
    made = []

    async def remember(request):
        made.append(request)

    rooms.client = SimpleNamespace(
        sip=sip,
        room=SimpleNamespace(create_room=remember),
        agent_dispatch=SimpleNamespace(create_dispatch=remember),
    )
    r = await Sessions(settings).reserve("phone", channel="outbound")
    r.call = "follow-up"
    await rooms.dial(r, TESTER)
    assert made[0].name == r.room and made[1].metadata == r.id + ":follow-up"
    participant = next(req for name, req in sip.calls if name == "create_sip_participant")
    assert (participant.sip_trunk_id, participant.sip_call_to) == ("ST_out", TESTER)
    assert participant.room_name == participant.participant_identity == "phone-" + r.id

    rooms.client.sip = FakeSip()  # `setup` has not created the outbound trunk
    with pytest.raises(RuntimeError, match="outbound_trunk_missing"):
        await rooms.dial(r, TESTER)


def test_dial_command_reports_why_the_api_refused(phone_settings):
    def refuse(request):
        assert request.headers["authorization"] == "Bearer " + phone_settings.internal_secret
        return httpx.Response(403, json={"detail": "number_not_allowed"})

    with pytest.raises(SystemExit, match="403.*number_not_allowed"):
        phone.dial(phone_settings, STRANGER, "", transport=httpx.MockTransport(refuse))

    def accept(request):
        return httpx.Response(201, json={"id": "a" * 32, "call": ""})

    assert phone.dial(phone_settings, TESTER, "", transport=httpx.MockTransport(accept)) == "a" * 32


def test_the_room_name_says_how_the_caller_arrived():
    sid = "a" * 32
    assert worker.channel_of("voice-" + sid) == "browser"
    assert worker.channel_of("phone-" + sid) == "outbound"
    assert worker.channel_of("inbound-_+919876543210_xyz") == "inbound"
    assert worker.caller_of("browser", sid) == "browser-" + sid
    assert worker.caller_of("outbound", sid) == "phone-" + sid


async def test_an_outgoing_call_opens_only_once_answered():
    room = rtc.EventEmitter()
    callee = SimpleNamespace(identity="phone-x", attributes={"sip.callStatus": "ringing"})
    stop = asyncio.Event()
    waiting = asyncio.create_task(worker.answered(room, callee, stop))
    await asyncio.sleep(0)
    room.emit("participant_attributes_changed", {}, SimpleNamespace(identity="other"))
    await asyncio.sleep(0)
    assert not waiting.done()
    callee.attributes["sip.callStatus"] = "active"
    room.emit("participant_attributes_changed", {"sip.callStatus": "active"}, callee)
    assert await asyncio.wait_for(waiting, 1)

    # A call that ends while ringing (declined, or the room went away) never opens.
    callee.attributes["sip.callStatus"] = "ringing"
    waiting = asyncio.create_task(worker.answered(room, callee, stop))
    await asyncio.sleep(0)
    stop.set()
    assert not await asyncio.wait_for(waiting, 1)


async def test_inbound_rooms_are_accepted_and_other_rooms_need_a_reservation():
    outcomes = []

    class Request:
        def __init__(self, room, metadata=""):
            self.job = SimpleNamespace(
                id="AJ_1", room=SimpleNamespace(name=room), metadata=metadata
            )

        async def accept(self, **kwargs):
            outcomes.append(("accept", kwargs["identity"]))

        async def reject(self):
            outcomes.append(("reject",))

    await worker.accept(Request("inbound-_+919876543210_xyz"))
    await worker.accept(Request("phone-" + "b" * 32, metadata="a" * 32))  # room/session mismatch
    assert outcomes == [("accept", "worker-AJ_1"), ("reject",)]
