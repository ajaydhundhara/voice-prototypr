"""Task 1.6: every route declares who may call it, refuses strangers, hides other workspaces,
and writes exactly one audit row per change."""

import re
import uuid

import psycopg

from crm.api import routes
from crm.db import libpq_url

PDF = b"%PDF-1.4\n% test file\n%%EOF\n"

# A body each write route accepts, so the checks below reach the route's own logic.
BODIES = {
    ("POST", "/v1/auth/login"): {"email": "x@example.test", "password": "x"},
    ("POST", "/v1/auth/invitations/accept"): {"token": "x", "password": "x"},
    ("POST", "/v1/auth/password-reset/request"): {"email": "x@example.test"},
    ("POST", "/v1/auth/password-reset/confirm"): {"token": "x", "password": "long enough pw"},
    ("POST", "/v1/me/password"): {"current_password": "x", "new_password": "long enough pw"},
    ("POST", "/v1/users"): {"email": "x@example.test", "name": "X", "roles": ["salesperson"]},
    ("PATCH", "/v1/users/{user_id}"): {"expected_revision": 1, "roles": ["salesperson"]},
    ("PATCH", "/v1/tenants/current"): {"expected_revision": 1},
}


def every_route():
    for path, route in routes():
        for method in sorted(route.methods):
            yield method, path, route


def fill(path: str, ids: dict[str, str]) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: ids.get(m.group(1), str(uuid.uuid4())), path)


async def call(api, method, path, ids):
    options = {}
    if (method, path) in BODIES:
        options["json"] = BODIES[(method, path)]
    if path == "/v1/files" and method == "POST":
        options["files"] = {"file": ("a.pdf", PDF, "application/pdf")}
        options["data"] = {"purpose": "material"}
    return await api.request(method, fill(path, ids), **options)


def test_every_route_declares_who_may_call_it():
    undeclared = [p for _, p, r in every_route() if not hasattr(r.endpoint, "crm_access")]
    assert undeclared == []


async def test_without_signing_in_every_protected_route_answers_401(crm, anonymous):
    wrong = []
    for method, path, route in every_route():
        if route.endpoint.crm_access.public:
            continue
        response = await call(anonymous, method, path, {})
        if response.status_code != 401:
            wrong.append(f"{method} {path}: {response.status_code}")
    assert wrong == []


async def test_another_workspaces_records_do_not_exist(a, b, login):
    other = await login(b, "admin")
    uploaded = await other.request(
        "POST",
        "/v1/files",
        files={"file": ("b.pdf", PDF, "application/pdf")},
        data={"purpose": "material"},
    )
    ids = {"user_id": b.user_id("sales"), "file_id": uploaded.json()["id"]}
    admin = await login(a, "admin")
    wrong, covered = [], set()
    for method, path, route in every_route():
        params = set(re.findall(r"\{(\w+)\}", path))
        if not params or route.endpoint.crm_access.public:
            continue
        covered |= params
        response = await call(admin, method, path, ids)
        if response.status_code != 404:
            wrong.append(f"{method} {path}: {response.status_code}")
    assert wrong == []
    assert covered <= set(ids), "add an id from workspace B for each new path parameter"


async def audit_rows(crm, tenant_id: str, request_id: str) -> int:
    # Row security is forced, so even the owner sees a workspace's rows only once it names it.
    with psycopg.connect(libpq_url(crm.settings.migration_database_url)) as connection:
        connection.execute("select set_config('app.tenant_id', %s, false)", (tenant_id,))
        return connection.execute(
            "select count(*) from audit_events where request_id = %s", (request_id,)
        ).fetchone()[0]


async def test_every_change_writes_exactly_one_audit_row(a, crm, login):
    admin = await login(a, "admin")
    sales = await login(a, "sales")
    tenant = (await admin.request("GET", "/v1/tenants/current")).json()
    users = (await admin.request("GET", "/v1/users")).json()["items"]
    manager = next(u for u in users if u["email"] == a.people["manager"].email)
    writes = [
        (
            admin,
            "PATCH",
            "/v1/tenants/current",
            {"json": {"expected_revision": tenant["revision"], "name": "Alpha Two"}},
        ),
        (
            admin,
            "POST",
            "/v1/users",
            {"json": {"email": "n@example.test", "name": "N", "roles": ["salesperson"]}},
        ),
        (
            admin,
            "PATCH",
            f"/v1/users/{manager['id']}",
            {"json": {"expected_revision": manager["revision"], "roles": ["manager", "approver"]}},
        ),
        (admin, "POST", f"/v1/users/{a.user_id('sales')}/password-reset", {}),
        (
            admin,
            "POST",
            "/v1/files",
            {"files": {"file": ("a.pdf", PDF, "application/pdf")}, "data": {"purpose": "material"}},
        ),
        (
            sales,
            "POST",
            "/v1/me/password",
            {
                "json": {
                    "current_password": a.people["sales"].password,
                    "new_password": "another long password",
                }
            },
        ),
        (sales, "POST", "/v1/auth/logout", {}),
    ]
    for number, (api, method, path, options) in enumerate(writes):
        request_id = f"write-{number}"
        response = await api.request(method, path, headers={"x-request-id": request_id}, **options)
        assert response.status_code < 300, (path, response.text)
        assert await audit_rows(crm, a.id, request_id) == 1, path
