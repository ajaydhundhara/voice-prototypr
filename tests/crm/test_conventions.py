"""Task 1.4: errors, request ids, the origin check, idempotency, revisions, paging, filters."""

from journey.api import Api

INVITE = {"email": "new.person@example.test", "name": "New Person", "roles": ["salesperson"]}


async def members(api: Api, **params) -> dict:
    return (await api.request("GET", "/v1/users", params=params)).json()


async def test_a_repeated_write_returns_the_first_answer_and_writes_once(a, login):
    admin = await login(a, "admin")
    headers = {"idempotency-key": "invite-once"}
    first = await admin.request("POST", "/v1/users", json=INVITE, headers=headers)
    again = await admin.request("POST", "/v1/users", json=INVITE, headers=headers)
    assert first.status_code == again.status_code == 201
    assert again.headers["idempotent-replay"] == "true"
    assert again.json()["user"] == first.json()["user"]
    # The one-time link is never stored, so a replay cannot hand it out again.
    assert "secret" in first.json() and "secret" not in again.json()
    assert again.headers["x-secret-omitted"] == "true"
    invited = [m for m in (await members(admin))["items"] if m["email"] == INVITE["email"]]
    assert len(invited) == 1


async def test_a_key_reused_for_a_different_request_is_refused(a, login):
    admin = await login(a, "admin")
    headers = {"idempotency-key": "reused"}
    await admin.request("POST", "/v1/users", json=INVITE, headers=headers)
    other = {**INVITE, "email": "someone.else@example.test"}
    refused = await admin.request("POST", "/v1/users", json=other, headers=headers)
    assert refused.status_code == 409
    assert refused.json()["code"] == "IDEMPOTENCY_CONFLICT"


async def test_a_write_without_a_key_is_refused(a, crm, login):
    admin = await login(a, "admin")
    raw = admin.http
    response = await raw.post("/v1/users", json=INVITE)
    assert response.status_code == 422
    assert response.json()["details"][0]["field"] == "Idempotency-Key"


async def test_a_stale_revision_is_refused_with_the_current_one(a, login):
    admin = await login(a, "admin")
    tenant = (await admin.request("GET", "/v1/tenants/current")).json()
    change = {"expected_revision": tenant["revision"], "name": "Alpha Homes"}
    assert (await admin.request("PATCH", "/v1/tenants/current", json=change)).status_code == 200
    stale = await admin.request("PATCH", "/v1/tenants/current", json=change)
    assert stale.status_code == 409
    assert stale.json()["code"] == "STALE_REVISION"
    assert stale.json()["current_revision"] == tenant["revision"] + 1


async def test_a_misspelled_filter_is_refused(a, login):
    admin = await login(a, "admin")
    response = await admin.request("GET", "/v1/users", params={"stauts": "active"})
    assert response.status_code == 422
    assert response.json()["details"] == [{"field": "stauts", "problem": "unknown parameter"}]


async def test_writes_from_another_origin_are_refused(a, crm, login):
    admin = await login(a, "admin")
    response = await admin.request(
        "PATCH",
        "/v1/tenants/current",
        json={"expected_revision": 1},
        headers={"origin": "https://evil.example"},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


async def test_every_response_carries_a_request_id_and_errors_repeat_it(a, anonymous):
    response = await anonymous.request("GET", "/v1/me", headers={"x-request-id": "trace-123"})
    assert response.status_code == 401
    assert response.headers["x-request-id"] == "trace-123"
    assert response.json() == {
        "code": "UNAUTHENTICATED",
        "message": "sign in first",
        "retryable": False,
        "request_id": "trace-123",
    }
    generated = await anonymous.request("GET", "/v1/me")
    assert len(generated.headers["x-request-id"]) == 32


async def test_lists_page_with_an_opaque_cursor(a, login):
    admin = await login(a, "admin")
    first = await members(admin, limit=2)
    assert len(first["items"]) == 2 and first["next_cursor"]
    rest = await members(admin, limit=2, cursor=first["next_cursor"])
    assert len(rest["items"]) == 1 and rest["next_cursor"] is None
    seen = [m["id"] for m in first["items"] + rest["items"]]
    assert len(set(seen)) == 3
    bad = await admin.request("GET", "/v1/users", params={"cursor": "not-a-cursor"})
    assert bad.status_code == 422
