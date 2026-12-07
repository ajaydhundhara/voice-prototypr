import asyncio
import hmac
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from livekit import api as livekit_api
from pydantic import BaseModel, Field

from policy_plane.loader import PolicyError, load_project
from policy_plane.script import call_choices

from .adapters import FakeASR, FakeLLM, FakeTTS
from .config import Settings
from .control import LiveRooms, Sessions
from .engine import DISCLOSURE, Engine
from .health import dependencies
from .speech import HarnessValidator

LOOPBACK = {"127.0.0.1", "::1"}
ACCESS_PER_CLIENT = 10  # attempts per minute
ACCESS_GLOBAL = 100


class Access(BaseModel):
    code: str = Field(max_length=256)


class StartSession(BaseModel):
    # A call type id from GET /voice/calls; empty or unknown falls back to the default.
    call: str = Field(default="", max_length=64, pattern=r"^[a-z0-9-]*$")


class PhoneCall(BaseModel):
    to: str = Field(pattern=r"^\+[1-9][0-9]{7,14}$")  # E.164
    call: str = Field(default="", max_length=64, pattern=r"^[a-z0-9-]*$")


class BrowserPhoneCall(BaseModel):
    # Indian numbers only from the page, so an exposed page cannot run up international calls.
    to: str = Field(pattern=r"^\+91[0-9]{10}$")
    call: str = Field(default="", max_length=64, pattern=r"^[a-z0-9-]*$")


class TextTurn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class Heartbeat(BaseModel):
    ready: bool


class WorkerState(BaseModel):
    joined: bool = False
    ended: bool = False


class FakePlayback:
    async def write(self, chunk):
        await asyncio.sleep(0)

    async def drain(self):
        pass

    def clear(self):
        pass


def create_app(settings: Settings | None = None, rooms=None) -> FastAPI:
    s = settings or Settings()
    sessions = Sessions(s)
    identities: dict[str, float] = {}
    attempts: dict[str, list[float]] = {}
    worker = {"seen": 0.0, "ready": False}
    client = httpx.AsyncClient(timeout=15, trust_env=False)
    media = rooms
    health_cache = {"at": 0.0, "value": {}}

    async def finish(r):
        # Do not release capacity until the cloud room has actually been removed.
        r.ending = True
        if r.engine:
            await r.engine.close()
        if media:
            await media.delete(r)
        r.events.clear()
        if sessions.current is r:
            sessions.current = None

    async def sweep():
        while True:
            await asyncio.sleep(1)
            now = time.monotonic()
            for key, expiry in list(identities.items()):
                if expiry < now:
                    identities.pop(key, None)
            r = sessions.current
            if r and sessions.expired(r):
                try:
                    await finish(r)
                except Exception:
                    pass  # keep reservation; retry deletion, fail closed

    @asynccontextmanager
    async def lifespan(app):
        nonlocal media
        if s.voice_mode == "live" and not s.missing() and media is None:
            media = LiveRooms(s)
        task = asyncio.create_task(sweep())
        yield
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if sessions.current:
            try:
                await finish(sessions.current)
            except Exception:
                pass  # room also has a departure timeout
        if media:
            await media.close()
        await client.aclose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.sessions, app.state.worker = sessions, worker

    def client_key(request: Request) -> str:
        host = request.client.host if request.client else ""
        # cloudflared connects from loopback and sets the real visitor address.
        if host in LOOPBACK and request.headers.get("cf-connecting-ip"):
            return request.headers["cf-connecting-ip"]
        return host

    @app.middleware("http")
    async def security(request: Request, call_next):
        # Worker callbacks are loopback-only; never serve them through the public tunnel.
        if request.url.path.startswith("/internal/") and "cf-connecting-ip" in request.headers:
            return Response(status_code=404)
        if request.method in {"POST", "DELETE", "PUT", "PATCH"} and not request.url.path.startswith(
            "/internal/"
        ):
            if request.headers.get("origin") != s.public_origin:
                return Response(status_code=403)
        try:
            if int(request.headers.get("content-length", "0")) > 32768:
                return Response(status_code=413)
        except ValueError:
            return Response(status_code=400)
        # Also bound chunked requests; Content-Length alone is not a body limit.
        if request.method in {"POST", "PUT", "PATCH"}:
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > 32768:
                    return Response(status_code=413)
            request._body = bytes(body)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; connect-src 'self' wss:; media-src 'self' blob:; "
            "style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        )
        response.headers["Permissions-Policy"] = "microphone=(self), camera=()"
        return response

    def owner(request):
        token = request.cookies.get("voice_demo", "")
        if identities.get(token, 0) < time.monotonic():
            raise HTTPException(401, "authentication_required")
        return token

    def owned(request, sid):
        identity = owner(request)
        r = sessions.current
        if not r or r.id != sid or r.owner != identity or r.ending:
            raise HTTPException(404, "session_not_found")
        return r

    def internal(request):
        if len(s.internal_secret) < 32 or not hmac.compare_digest(
            request.headers.get("authorization", ""), "Bearer " + s.internal_secret
        ):
            raise HTTPException(403, "worker_authentication_required")

    @app.get("/health")
    async def health():
        missing = s.missing()
        access = "code" if s.demo_access_code else "open"
        if missing:
            return {
                "status": "missing_configuration",
                "missing": missing,
                "mode": s.voice_mode,
                "access": access,
            }
        now = time.monotonic()
        if now - health_cache["at"] > 5:
            health_cache.update(at=now, value=await dependencies(s, client))
        components = dict(health_cache["value"])
        if s.voice_mode == "live":
            components["worker"] = (
                "ready" if worker["ready"] and now - worker["seen"] < 10 else "unavailable"
            )
        ready = all(value in {"ready", "fake"} for value in components.values())
        return {
            "status": "ready" if ready else "unavailable",
            "components": components,
            "mode": s.voice_mode,
            "access": access,
            "phone": s.voice_mode == "live" and bool(s.sip_trunk_id),
        }

    @app.post("/voice/access")
    async def access(body: Access, request: Request, response: Response):
        now = time.monotonic()
        for key in list(attempts):
            attempts[key] = [stamp for stamp in attempts[key] if now - stamp < 60]
            if not attempts[key]:
                del attempts[key]
        # Per client, so one visitor cannot lock the operator out; the global ceiling still
        # bounds guessing spread across many addresses.
        mine = attempts.setdefault(client_key(request), [])
        if len(mine) >= ACCESS_PER_CLIENT or sum(map(len, attempts.values())) >= ACCESS_GLOBAL:
            raise HTTPException(429, "try_again_later")
        mine.append(now)
        # Open access (no code configured) still issues the cookie identifying the session owner.
        code = s.demo_access_code
        if code and (len(code) < 6 or not hmac.compare_digest(body.code, code)):
            raise HTTPException(401, "invalid_access_code")
        token = secrets.token_urlsafe(32)
        identities[token] = now + 3600
        response.set_cookie(
            "voice_demo",
            token,
            httponly=True,
            secure=s.public_origin.startswith("https:"),
            samesite="strict",
            max_age=3600,
            path="/",
        )
        return {"ok": True}

    @app.get("/voice/calls")
    async def calls():
        """The call types the project defines, for the operator's selector. Empty without a
        project: the generic demo has one unnamed call."""
        if not s.project_dir:
            return {"calls": []}
        try:
            tenant, _ = load_project(Path(s.project_dir))
        except (OSError, PolicyError):
            return {"calls": []}
        return {"calls": call_choices(tenant)}

    @app.post("/voice/sessions", status_code=201)
    async def start(request: Request, body: StartSession | None = None):
        identity = owner(request)
        if (await health())["status"] != "ready":
            raise HTTPException(503, "dependencies_not_ready")
        try:
            r = await sessions.reserve(identity)
        except RuntimeError as exc:
            raise HTTPException(409, "busy") from exc
        r.call = (body.call if body else "") or ""
        try:
            result = {"id": r.id, "mode": s.voice_mode, "call": r.call}
            if s.voice_mode == "live":
                if not media:
                    raise RuntimeError("media_unavailable")
                async with asyncio.timeout(15):
                    result.update(await media.create(r))
            else:

                async def emit(event):
                    r.events.append(event)
                    r.events[:] = r.events[-256:]

                r.engine = Engine(
                    r.id, FakeASR(), FakeLLM(), FakeTTS(), HarnessValidator(), FakePlayback(), emit
                )
                r.joined = True
                await r.engine.say(DISCLOSURE)
            return result
        except Exception as exc:
            try:
                await finish(r)
            except Exception:
                r.ending = True
            raise HTTPException(503, "session_start_failed") from exc

    @app.delete("/voice/sessions/{sid}", status_code=204)
    async def end(sid: str, request: Request):
        r = owned(request, sid)
        try:
            await finish(r)
        except Exception as exc:
            raise HTTPException(503, "cleanup_pending") from exc
        return Response(status_code=204)

    @app.post("/voice/sessions/{sid}/heartbeat")
    async def heartbeat(sid: str, request: Request):
        r = owned(request, sid)
        r.seen = time.monotonic()
        # Lets the browser align its clock with event timestamps for audible-latency metrics.
        return {"ok": True, "server_time": time.time()}

    @app.get("/voice/sessions/{sid}/events")
    async def events(sid: str, request: Request, after: int = 0):
        r = owned(request, sid)
        return [event for event in r.events if event["sequence"] > after]

    @app.post("/voice/sessions/{sid}/turn")
    async def fake_turn(sid: str, body: TextTurn, request: Request):
        r = owned(request, sid)
        if s.voice_mode != "fake":
            raise HTTPException(404)
        await r.engine.submit(text=body.text)
        return {"ok": True}

    async def place_call(owner_id: str, to: str, call: str, reason: bool) -> dict:
        """Ring `to` through the SIP trunk and put the agent on the call once answered."""
        if s.voice_mode != "live" or not media or not s.sip_trunk_id:
            raise HTTPException(503, "phone_calls_not_configured")
        if (await health())["status"] != "ready":
            raise HTTPException(503, "dependencies_not_ready")
        try:
            r = await sessions.reserve(owner_id, phone=True)
        except RuntimeError as exc:
            raise HTTPException(409, "busy") from exc
        r.call = call
        try:
            async with asyncio.timeout(15):
                await media.create(r)
            async with asyncio.timeout(60):
                await media.dial(r, to)
        except Exception as exc:
            try:
                await finish(r)
            except Exception:
                r.ending = True
            if isinstance(exc, livekit_api.SipCallError):
                detail = f"call_not_answered: {exc}" if reason else "call_not_answered"
                raise HTTPException(502, detail) from exc
            raise HTTPException(503, "call_start_failed") from exc
        return {"id": r.id, "mode": "phone", "call": r.call}

    @app.post("/voice/phone-calls", status_code=201)
    async def browser_phone_call(body: BrowserPhoneCall, request: Request):
        """The page's "Call phone": the caller owns the session and can end it like any other."""
        identity = owner(request)
        # Without an access code anyone reaching the page could make it dial; allow that only
        # on this machine, never through a public tunnel or from another machine.
        tunneled = (
            not request.client
            or request.client.host not in LOOPBACK
            or "cf-connecting-ip" in request.headers
            or "x-forwarded-for" in request.headers  # ngrok and other proxies
        )
        if not s.demo_access_code and tunneled:
            raise HTTPException(403, "access_code_required")
        return await place_call(identity, body.to, body.call, reason=False)

    @app.post("/internal/calls", status_code=201)
    async def phone_call(body: PhoneCall, request: Request):
        internal(request)
        return await place_call("phone", body.to, body.call, reason=True)

    @app.post("/internal/worker")
    async def worker_heartbeat(body: Heartbeat, request: Request):
        internal(request)
        worker.update(seen=time.monotonic(), ready=body.ready)
        return {"ok": True}

    @app.post("/internal/sessions/{sid}")
    async def worker_session(sid: str, body: WorkerState, request: Request):
        internal(request)
        r = sessions.current
        if not r or r.id != sid or r.ending:
            raise HTTPException(404)
        r.worker_seen = time.monotonic()
        r.joined = r.joined or body.joined
        if body.ended:
            await finish(r)
        return {"ok": True}

    dist = Path(__file__).resolve().parents[2] / "dist"
    if dist.exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/")
        async def index():
            return FileResponse(dist / "index.html")

    return app


app = create_app()
