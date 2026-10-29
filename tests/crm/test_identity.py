"""Task 1.5: sign-in, sessions, invitations, password resets, roles and the team."""

from datetime import timedelta

from journey.api import Api, sign_in

from crm.identity.sessions import COOKIE


async def status(api: Api, method: str, path: str, **options) -> int:
    return (await api.request(method, path, **options)).status_code


async def test_a_member_signs_in_and_out(a, login):
    sales = await login(a, "sales")
    me = (await sales.request("GET", "/v1/me")).json()
    assert me["user"]["email"] == a.people["sales"].email
    assert me["workspace"]["slug"] == "alpha"
    assert me["roles"] == ["salesperson"]
    assert await status(sales, "POST", "/v1/auth/logout") == 200
    assert await status(sales, "GET", "/v1/me") == 401


async def test_the_session_cookie_is_http_only_secure_and_lax(a, crm):
    api = Api(crm.app)
    person = a.people["sales"]
    response = await api.request(
        "POST", "/v1/auth/login", json={"email": person.email, "password": person.password}
    )
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE}=")
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=lax" in cookie


async def test_a_wrong_password_or_unknown_email_is_refused_alike(a, anonymous):
    for email in (a.people["sales"].email, "nobody@example.test"):
        response = await anonymous.request(
            "POST", "/v1/auth/login", json={"email": email, "password": "wrong password here"}
        )
        assert response.status_code == 401
        assert response.json()["message"] == "the email or password is wrong"


async def test_someone_in_two_workspaces_names_the_one_to_sign_in_to(a, b, crm, login):
    admin = await login(a, "admin")
    person = b.people["sales"]
    invited = await admin.request(
        "POST",
        "/v1/users",
        json={"email": person.email, "name": person.name, "roles": ["manager"]},
    )
    token = invited.json()["secret"]["invitation"]["token"]
    accepted = await Api(crm.app).request(
        "POST", "/v1/auth/invitations/accept", json={"token": token, "password": person.password}
    )
    assert accepted.status_code == 200

    unnamed = await Api(crm.app).request(
        "POST", "/v1/auth/login", json={"email": person.email, "password": person.password}
    )
    assert unnamed.status_code == 422
    assert unnamed.json()["details"][0]["choices"] == ["alpha", "beta"]
    named = await Api(crm.app).request(
        "POST",
        "/v1/auth/login",
        json={"email": person.email, "password": person.password, "workspace": "alpha"},
    )
    assert named.json()["roles"] == ["manager"]


async def test_a_password_change_ends_the_other_sessions(a, crm, login):
    here = await login(a, "sales")
    elsewhere = await login(a, "sales")
    new = "a brand new password"
    changed = await here.request(
        "POST",
        "/v1/me/password",
        json={"current_password": a.people["sales"].password, "new_password": new},
    )
    assert changed.status_code == 200
    assert await status(elsewhere, "GET", "/v1/me") == 401
    assert await status(here, "GET", "/v1/me") == 200
    again = await sign_in(crm.app, a.people["sales"].email, new)
    assert await status(again, "GET", "/v1/me") == 200


async def test_the_last_admin_cannot_be_removed(a, login):
    admin = await login(a, "admin")
    me = (await admin.request("GET", "/v1/users", params={"status": "active"})).json()
    record = next(m for m in me["items"] if m["email"] == a.people["admin"].email)
    demote = {"expected_revision": record["revision"], "roles": ["manager"]}
    refused = await admin.request("PATCH", f"/v1/users/{record['id']}", json=demote)
    assert refused.status_code == 409
    assert refused.json()["details"] == {"check": "last_admin"}
    removed = {"expected_revision": record["revision"], "status": "removed"}
    assert (
        await admin.request("PATCH", f"/v1/users/{record['id']}", json=removed)
    ).status_code == 409

    manager = next(m for m in me["items"] if m["email"] == a.people["manager"].email)
    promote = {"expected_revision": manager["revision"], "roles": ["manager", "admin"]}
    assert (
        await admin.request("PATCH", f"/v1/users/{manager['id']}", json=promote)
    ).status_code == 200
    assert (
        await admin.request("PATCH", f"/v1/users/{record['id']}", json=demote)
    ).status_code == 200


async def test_an_invitation_is_accepted_once_and_signs_the_person_in(a, crm, login):
    admin = await login(a, "admin")
    invited = await admin.request(
        "POST",
        "/v1/users",
        json={"email": "invitee@example.test", "name": "Invitee", "roles": ["salesperson"]},
    )
    link = invited.json()["secret"]["invitation"]
    assert link["link"].startswith("https://crm.test/invitation#token=")
    newcomer = Api(crm.app)
    body = {"token": link["token"], "password": "invitee's own password", "name": "Invitee Two"}
    accepted = await newcomer.request("POST", "/v1/auth/invitations/accept", json=body)
    assert accepted.status_code == 200
    assert accepted.json()["user"]["name"] == "Invitee Two"
    assert await status(newcomer, "GET", "/v1/me") == 200
    reused = await Api(crm.app).request("POST", "/v1/auth/invitations/accept", json=body)
    assert reused.status_code == 403


async def test_an_admin_reset_link_sets_a_new_password_and_ends_old_sessions(a, crm, login):
    admin = await login(a, "admin")
    sales = await login(a, "sales")
    link = await admin.request("POST", f"/v1/users/{a.user_id('sales')}/password-reset")
    token = link.json()["secret"]["password_reset"]["token"]
    confirm = {"token": token, "password": "a reset password ok"}
    confirmed = await Api(crm.app).request("POST", "/v1/auth/password-reset/confirm", json=confirm)
    assert confirmed.status_code == 200
    assert await status(sales, "GET", "/v1/me") == 401
    fresh = await sign_in(crm.app, a.people["sales"].email, "a reset password ok")
    assert await status(fresh, "GET", "/v1/me") == 200


async def test_a_reset_request_is_always_accepted(anonymous):
    for email in ("nobody@example.test", "x@example.test"):
        response = await anonymous.request(
            "POST", "/v1/auth/password-reset/request", json={"email": email}
        )
        assert response.status_code == 202


async def test_a_session_ends_after_twelve_idle_hours(a, clock, login):
    sales = await login(a, "sales")
    clock.advance(hours=11)
    assert await status(sales, "GET", "/v1/me") == 200  # use keeps it alive
    clock.advance(hours=11, minutes=59)
    assert await status(sales, "GET", "/v1/me") == 200
    clock.advance(hours=12, minutes=1)
    assert await status(sales, "GET", "/v1/me") == 401


async def test_a_session_ends_after_fourteen_days_however_busy(a, clock, login):
    sales = await login(a, "sales")
    started = clock.now()
    while clock.now() - started < timedelta(days=14):
        assert await status(sales, "GET", "/v1/me") == 200
        clock.advance(hours=11)
    assert await status(sales, "GET", "/v1/me") == 401


async def test_roles_limit_who_may_do_what(a, login):
    sales = await login(a, "sales")
    invite = {"email": "x@example.test", "name": "X", "roles": ["salesperson"]}
    assert await status(sales, "POST", "/v1/users", json=invite) == 403
    assert await status(sales, "GET", "/v1/audit-events") == 403
    assert await status(sales, "GET", "/v1/users") == 200
    manager = await login(a, "manager")
    assert await status(manager, "GET", "/v1/audit-events") == 200
    assert await status(manager, "POST", "/v1/users", json=invite) == 403


async def test_a_removed_member_is_signed_out_of_that_workspace(a, login):
    admin = await login(a, "admin")
    sales = await login(a, "sales")
    record = next(
        m
        for m in (await admin.request("GET", "/v1/users")).json()["items"]
        if m["email"] == a.people["sales"].email
    )
    removed = await admin.request(
        "PATCH",
        f"/v1/users/{record['id']}",
        json={"expected_revision": record["revision"], "status": "removed"},
    )
    assert removed.json()["status"] == "removed"
    assert await status(sales, "GET", "/v1/me") == 401


async def test_the_workspace_settings_are_validated(a, login):
    admin = await login(a, "admin")
    tenant = (await admin.request("GET", "/v1/tenants/current")).json()
    assert tenant["settings"]["dispatch_enabled"] is True
    unknown = await admin.request(
        "PATCH",
        "/v1/tenants/current",
        json={"expected_revision": tenant["revision"], "settings": {"colour": "blue"}},
    )
    assert unknown.status_code == 422
    stranger = await admin.request(
        "PATCH",
        "/v1/tenants/current",
        json={
            "expected_revision": tenant["revision"],
            "settings": {"default_owner_user_id": "00000000-0000-0000-0000-000000000001"},
        },
    )
    assert stranger.status_code == 422
    owner = await admin.request(
        "PATCH",
        "/v1/tenants/current",
        json={
            "expected_revision": tenant["revision"],
            "settings": {"default_owner_user_id": a.user_id("sales")},
        },
    )
    assert owner.json()["settings"]["default_owner_user_id"] == a.user_id("sales")
    assert owner.json()["settings"]["limits"]["contacts_per_day"] == 3
