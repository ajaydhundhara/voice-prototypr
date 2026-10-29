"""The CRM's HTTP API. Run it with `python -m crm.api` (or `scripts/run-crm-api`)."""

import asyncio
import re
import sys
import uuid
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .clock import Clock, SystemClock
from .db import create_engine, libpq_url, reachable, sessionmaker
from .identity import routes as identity
from .platform import errors, files, stream
from .platform.context import WRITES
from .platform.files import LocalStorage, Storage
from .settings import Settings, SettingsError

# Each router, with the prefix it is served under.
ROUTERS = [("/v1", identity.router), ("/v1", files.router), ("/v1", stream.router)]
REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


def routes() -> list[tuple[str, object]]:
    """Every CRM route with its full path, for the route-table test."""
    return [(prefix + route.path, route) for prefix, router in ROUTERS for route in router.routes]


def create_app(
    settings: Settings | None = None, *, clock: Clock | None = None, storage: Storage | None = None
) -> FastAPI:
    s = (settings or Settings()).require()

    @asynccontextmanager
    async def lifespan(app):
        app.state.engine = create_engine(s)
        app.state.sessions = sessionmaker(app.state.engine)
        app.state.hub = stream.Hub(app.state.sessions)
        listener = None
        if s.stream_listen:
            ready = asyncio.Event()
            listener = asyncio.create_task(
                stream.listen(libpq_url(s.database_url), app.state.hub, ready)
            )
            app.state.stream_ready = ready
        try:
            yield
        finally:
            await stream.stop(listener)
            await app.state.engine.dispose()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = s
    app.state.clock = clock or SystemClock()
    app.state.storage = storage or LocalStorage(s.files_dir)
    errors.install(app)

    @app.middleware("http")
    async def request_id_and_origin(request: Request, call_next):
        given = request.headers.get("x-request-id", "")
        request.state.request_id = given if REQUEST_ID.match(given) else uuid.uuid4().hex
        if (
            request.url.path.startswith("/v1/")
            and request.method in WRITES
            and request.headers.get("origin") != s.web_origin
        ):
            response = JSONResponse(
                errors.body(request, "FORBIDDEN", "writes must come from the CRM web app"),
                status_code=403,
            )
        else:
            response = await call_next(request)
        response.headers["X-Request-Id"] = request.state.request_id
        return response

    for prefix, router in ROUTERS:
        app.include_router(router, prefix=prefix)

    @app.get("/health")
    async def health():
        ok = await reachable(app.state.engine, s.database_connect_timeout_s + 1)
        return JSONResponse(
            {"ok": ok, "database": "reachable" if ok else "unreachable"},
            status_code=200 if ok else 503,
        )

    return app


def main() -> None:
    try:
        settings = Settings().require()
    except SettingsError as error:
        sys.exit(str(error))
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
