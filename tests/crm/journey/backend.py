"""The one hook the journey needs from the backend itself: `crm.testing.backend`.

Task 1.1 creates `crm.testing`, and later tasks fill it in. The contract:

    crm.testing.backend(*, clock, dispatcher, whatsapp, model, worker_secret)

An async context manager. It starts from an empty database, builds the CRM application wired
to the fakes below, runs the application's startup and shutdown, and yields an object with:

    app             the ASGI application
    await create_workspace(name=, slug=, timezone=, members=[Member, ...])
                    creates a workspace and its members directly, as `python -m crm.seed`
                    does, since no route creates either. Returns a mapping with the
                    workspace's "id" and "users": {email: user id}
    await run_pending_jobs()
                    runs every background job that is due at the clock's time and returns how
                    many ran

The fakes:

    clock           FakeClock: the backend reads the time from it and from nothing else
    dispatcher      FakeDispatcher: stands in for LiveKit rooms and voice worker dispatch
    whatsapp        FakeWhatsApp: every Graph API request goes through its `transport`; its
                    `app_secret` signs webhooks and its `verify_token` answers Meta's check
    model           FakeModel: stands in for the provider behind the agent layer
    worker_secret   the voice worker's service secret, sent with its heartbeat
"""

import importlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from types import ModuleType

from .core import NotYetBuilt, check, field


@dataclass(frozen=True)
class Member:
    email: str
    name: str
    roles: tuple[str, ...]
    password: str


@dataclass(frozen=True)
class Workspace:
    id: str
    users: dict[str, str]


@asynccontextmanager
async def open_backend(**fakes) -> AsyncIterator[object]:
    hook = getattr(_testing_module(), "backend", None)
    check(hook is not None, "crm.testing.backend, the hook that builds a backend for tests")
    async with hook(**fakes) as backend:
        yield backend


def hook_method(backend, name: str, task: str):
    """A method of the backend hook, which later tasks add one by one."""
    method = getattr(backend, name, None)
    check(method is not None, f"crm.testing's backend.{name} (task {task})")
    return method


async def create_workspace(backend, **details) -> Workspace:
    created = await hook_method(backend, "create_workspace", "1.5")(**details)
    users = field(created, "users")
    return Workspace(id=str(field(created, "id")), users={k: str(v) for k, v in users.items()})


def _testing_module() -> ModuleType:
    try:
        return importlib.import_module("crm.testing")
    except ModuleNotFoundError as error:
        # Only the backend's own absence means "not built yet"; a missing dependency inside
        # it is a real error.
        if error.name in ("crm", "crm.testing"):
            raise NotYetBuilt("the crm package and its test hook crm.testing (task 1.1)") from None
        raise
