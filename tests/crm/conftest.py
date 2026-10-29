"""Shared fixtures for the CRM tests, and a report of where each unfinished journey step stopped."""

import secrets
from dataclasses import dataclass

import psycopg
import pytest
from journey import JourneyIncomplete
from journey.api import Api, sign_in
from journey.data import JOURNEY_START
from journey.fakes import FakeClock

from crm import testing

_stopped_at: dict[str, str] = {}


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    expected = item.get_closest_marker("xfail") is not None
    if expected and call.excinfo is not None and isinstance(call.excinfo.value, JourneyIncomplete):
        _stopped_at[item.name] = f"{type(call.excinfo.value).__name__}: {call.excinfo.value}"
    return report


def pytest_terminal_summary(terminalreporter):
    if not _stopped_at:
        return
    terminalreporter.section("first journey: where each unfinished step stops")
    for name, reason in _stopped_at.items():
        terminalreporter.write_line(f"{name}: {reason}")


# The foundation's fixtures: a migrated, emptied test database per test, two workspaces, and
# signed-in clients. Tests that need the database skip with a clear message when it is not set
# up (scripts/crm-db create).


@dataclass(frozen=True)
class Person:
    email: str
    name: str
    roles: tuple[str, ...]
    password: str


@dataclass
class Workspace:
    id: str
    slug: str
    people: dict[str, Person]
    users: dict[str, str]

    def user_id(self, key: str) -> str:
        return self.users[self.people[key].email]


@pytest.fixture
def clock():
    return FakeClock(JOURNEY_START)


@pytest.fixture
async def crm(clock, tmp_path):
    try:
        async with testing.backend(clock=clock, files_dir=str(tmp_path / "files")) as backend:
            yield backend
    except psycopg.OperationalError as error:
        pytest.skip(f"the CRM test database is not set up (scripts/crm-db create): {error}")


async def make_workspace(crm, slug: str, people: dict[str, tuple[str, tuple[str, ...]]]):
    persons = {
        key: Person(f"{slug}-{key}@example.test", name, roles, secrets.token_urlsafe(16))
        for key, (name, roles) in people.items()
    }
    created = await crm.create_workspace(
        name=slug.upper(), slug=slug, timezone="Asia/Kolkata", members=list(persons.values())
    )
    return Workspace(
        str(created["id"]), slug, persons, {k: str(v) for k, v in created["users"].items()}
    )


TEAM = {
    "admin": ("Admin", ("admin", "approver", "content_editor")),
    "manager": ("Manager", ("manager",)),
    "sales": ("Sales", ("salesperson",)),
}


@pytest.fixture
async def a(crm):
    return await make_workspace(crm, "alpha", TEAM)


@pytest.fixture
async def b(crm):
    return await make_workspace(crm, "beta", TEAM)


@pytest.fixture
def login(crm):
    clients: list[Api] = []

    async def as_person(workspace: Workspace, key: str, password: str | None = None) -> Api:
        person = workspace.people[key]
        api = await sign_in(crm.app, person.email, password or person.password)
        clients.append(api)
        return api

    yield as_person


@pytest.fixture
def anonymous(crm):
    return Api(crm.app)
