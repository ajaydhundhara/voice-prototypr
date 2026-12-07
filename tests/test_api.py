import asyncio
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx

from voice_plane.api import create_app
from voice_plane.control import Sessions

TENANT_DIR = Path(__file__).resolve().parents[1] / "projects/ats-homekraft"


@asynccontextmanager
async def authenticated(app, settings):
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://localhost:8000",
        headers={"origin": settings.public_origin},
    )
    result = await client.post("/voice/access", json={"code": settings.demo_access_code})
    assert result.status_code == 200
    assert "HttpOnly" in result.headers["set-cookie"]
    assert "SameSite=strict" in result.headers["set-cookie"]
    try:
        yield client
    finally:
        await client.aclose()


async def test_auth_origin_ownership_and_capacity(settings):
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
        ) as anonymous:
            assert (await anonymous.post("/voice/sessions")).status_code == 403
            assert (
                await anonymous.post("/voice/sessions", headers={"origin": settings.public_origin})
            ).status_code == 401
        async with (
            authenticated(app, settings) as client,
            authenticated(app, settings) as other,
        ):
            responses = await asyncio.gather(
                client.post("/voice/sessions"), other.post("/voice/sessions")
            )
            assert sorted(r.status_code for r in responses) == [201, 409]
            index = next(i for i, r in enumerate(responses) if r.status_code == 201)
            creator, stranger = (client, other) if index == 0 else (other, client)
            sid = responses[index].json()["id"]
            assert (await stranger.delete(f"/voice/sessions/{sid}")).status_code == 404
            assert (await stranger.get(f"/voice/sessions/{sid}/events")).status_code == 404
            beat = await creator.post(f"/voice/sessions/{sid}/heartbeat")
            assert abs(beat.json()["server_time"] - time.time()) < 5
            assert (
                await creator.post(f"/voice/sessions/{sid}/turn", json={"text": "Namaste"})
            ).status_code == 200
            await app.state.sessions.current.engine.task
            events = (await creator.get(f"/voice/sessions/{sid}/events")).json()
            assert any(e["type"] == "transcript" for e in events)
            assert (await creator.delete(f"/voice/sessions/{sid}")).status_code == 204
            assert app.state.sessions.current is None
            assert (await stranger.post("/voice/sessions")).status_code == 201


async def test_reservation_expires_at_30_seconds_and_liveness_at_15(settings):
    now = [100.0]
    sessions = Sessions(settings, clock=lambda: now[0])
    r = await sessions.reserve("owner")
    now[0] = 129.9
    assert not sessions.expired(r)
    now[0] = 130
    assert sessions.expired(r)
    r.joined = True
    r.seen = 130
    now[0] = 144.9
    assert not sessions.expired(r)
    now[0] = 145
    assert sessions.expired(r)


async def test_health_distinguishes_missing_and_fake(settings):
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            assert (await client.get("/health")).json()["status"] == "ready"
            settings.demo_access_code = "short"
            result = (await client.get("/health")).json()
            assert result["status"] == "missing_configuration"
            assert "internal_secret" not in str(result)


async def test_worker_callbacks_require_secret_and_existing_session(settings):
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with authenticated(app, settings) as client:
            assert (await client.post("/internal/worker", json={"ready": True})).status_code == 403
            headers = {"Authorization": "Bearer " + settings.internal_secret}
            assert (
                await client.post("/internal/worker", json={"ready": True}, headers=headers)
            ).status_code == 200
            assert app.state.worker["seen"] <= time.monotonic()
            assert (
                await client.post("/internal/sessions/nope", json={"joined": True}, headers=headers)
            ).status_code == 404


async def test_access_rate_limit(settings):
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
            headers={"origin": settings.public_origin},
        ) as client:
            visitor = {"cf-connecting-ip": "203.0.113.7"}
            for _ in range(10):
                assert (
                    await client.post("/voice/access", json={"code": "wrong"}, headers=visitor)
                ).status_code == 401
            assert (
                await client.post("/voice/access", json={"code": "wrong"}, headers=visitor)
            ).status_code == 429
            # Another client (here, the operator on loopback) is not locked out.
            assert (
                await client.post("/voice/access", json={"code": settings.demo_access_code})
            ).status_code == 200


async def test_internal_routes_are_not_served_through_the_tunnel(settings):
    app = create_app(settings)
    headers = {"authorization": "Bearer " + settings.internal_secret}
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            tunneled = {**headers, "cf-connecting-ip": "203.0.113.7"}
            assert (
                await client.post("/internal/worker", json={"ready": True}, headers=tunneled)
            ).status_code == 404
            assert (
                await client.post("/internal/worker", json={"ready": True}, headers=headers)
            ).status_code == 200


async def test_cloud_cleanup_failure_keeps_capacity_reserved(settings):
    class BrokenRooms:
        async def delete(self, reservation):
            raise RuntimeError("cloud_unavailable")

        async def close(self):
            pass

    app = create_app(settings, rooms=BrokenRooms())
    async with app.router.lifespan_context(app):
        async with authenticated(app, settings) as client:
            sid = (await client.post("/voice/sessions")).json()["id"]
            assert (await client.delete(f"/voice/sessions/{sid}")).status_code == 503
            assert (await client.post("/voice/sessions")).status_code == 409
            assert app.state.sessions.current.ending


async def test_live_health_accepts_reference_qwen_lora_model_name(settings):
    from voice_plane.health import dependencies

    settings.voice_mode = "live"
    settings.qwen_model = "mlx-community/Qwen3-TTS-12Hz-0.6B-Base-8bit"
    settings.llm_model = "hosted-model"
    settings.gemma_health_url = "http://gemma/health"
    settings.qwen_health_url = "http://qwen/health"
    settings.llm_health_url = "http://llm/models"
    bodies = {
        "gemma": {"status": "healthy"},
        "qwen": {"ok": True, "loaded_models": [settings.qwen_model + "+lora:org/hindi-lora"]},
        "llm": {"data": [{"id": "hosted-model"}]},
    }
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json=bodies[r.url.host]))
    async with httpx.AsyncClient(transport=transport) as client:
        assert await dependencies(settings, client) == {
            "gemma": "ready",
            "qwen": "ready",
            "llm": "ready",
        }
        bodies["qwen"]["loaded_models"] = []
        assert (await dependencies(settings, client))["qwen"] == "model_not_loaded"


async def test_open_access_without_code_still_identifies_session_owner(settings):
    settings.demo_access_code = ""
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        health = (
            await httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
            ).get("/health")
        ).json()
        assert health["status"] == "ready" and health["access"] == "open"
        async with authenticated(app, settings) as client, authenticated(app, settings) as other:
            sid = (await client.post("/voice/sessions")).json()["id"]
            assert (await other.post("/voice/sessions")).status_code == 409
            assert (await other.delete(f"/voice/sessions/{sid}")).status_code == 404
            assert (await client.delete(f"/voice/sessions/{sid}")).status_code == 204


async def test_configured_code_rejects_empty_code(settings):
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://localhost:8000",
            headers={"origin": settings.public_origin},
        ) as client:
            assert (await client.get("/health")).json()["access"] == "code"
            assert (await client.post("/voice/access", json={"code": ""})).status_code == 401


async def test_the_selector_lists_the_projects_calls_and_the_choice_reaches_dispatch(settings):
    """The operator picks a call type; the API records it for the worker's dispatch."""
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with authenticated(app, settings) as client:
            # Without a project there is nothing to choose between.
            assert (await client.get("/voice/calls")).json() == {"calls": []}
        settings.project_dir = str(TENANT_DIR / "grandstand")
        async with authenticated(app, settings) as client:
            calls = (await client.get("/voice/calls")).json()["calls"]
            assert [c["id"] for c in calls] == ["intro", "follow-up"]
            assert calls[1]["label"] == "Brochure follow-up and site visit"
            created = (await client.post("/voice/sessions", json={"call": "follow-up"})).json()
            assert created["call"] == "follow-up"
            assert app.state.sessions.current.call == "follow-up"
            await client.delete(f"/voice/sessions/{created['id']}")
            # No selection keeps the default, and a malformed one is refused outright.
            plain = (await client.post("/voice/sessions")).json()
            assert plain["call"] == ""
            await client.delete(f"/voice/sessions/{plain['id']}")
            refused = await client.post("/voice/sessions", json={"call": "Bad Call"})
            assert refused.status_code == 422


async def test_phone_reservation_waits_for_answer_and_needs_no_browser_heartbeat(settings):
    now = [100.0]
    sessions = Sessions(settings, clock=lambda: now[0])
    r = await sessions.reserve("phone", phone=True)
    now[0] = 174.9  # still ringing
    assert not sessions.expired(r)
    now[0] = 175
    assert sessions.expired(r)
    r.joined = True
    r.worker_seen = 175
    now[0] = 189.9  # no browser heartbeat ever arrives on a phone call
    assert not sessions.expired(r)
    now[0] = 190
    assert sessions.expired(r)


async def test_phone_call_endpoint_is_internal_and_off_unless_configured(settings):
    app = create_app(settings)
    headers = {"Authorization": "Bearer " + settings.internal_secret}
    async with app.router.lifespan_context(app):
        async with authenticated(app, settings) as client:
            call = {"to": "+919999999999"}
            assert (await client.post("/internal/calls", json=call)).status_code == 403
            bad = await client.post("/internal/calls", json={"to": "9999999999"}, headers=headers)
            assert bad.status_code == 422
            off = await client.post("/internal/calls", json=call, headers=headers)
            assert off.status_code == 503
            assert off.json()["detail"] == "phone_calls_not_configured"
            assert app.state.sessions.current is None


async def test_browser_phone_call_needs_access_an_indian_number_and_a_trunk(settings):
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        origin = {"Origin": settings.public_origin}
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost:8000", headers=origin
        ) as stranger:
            call = {"to": "+919999999999"}
            assert (await stranger.post("/voice/phone-calls", json=call)).status_code == 401
        async with authenticated(app, settings) as client:
            abroad = await client.post("/voice/phone-calls", json={"to": "+15105550100"})
            assert abroad.status_code == 422
            off = await client.post("/voice/phone-calls", json=call)
            assert off.status_code == 503
            assert off.json()["detail"] == "phone_calls_not_configured"
            assert (await client.get("/health")).json()["phone"] is False


async def test_open_access_page_cannot_dial_through_the_public_tunnel(settings):
    settings.demo_access_code = ""
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with authenticated(app, settings) as client:
            for header in ("cf-connecting-ip", "x-forwarded-for"):
                blocked = await client.post(
                    "/voice/phone-calls",
                    json={"to": "+919999999999"},
                    headers={header: "203.0.113.7"},
                )
                assert blocked.status_code == 403
                assert blocked.json()["detail"] == "access_code_required"
