"""Task 1.8: uploads, private storage, and short-lived signed download links."""

from crm.platform import files

PDF = b"%PDF-1.4\n% a test brochure\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


async def upload(
    api, data=PDF, name="brochure.pdf", content_type="application/pdf", purpose="material"
):
    return await api.request(
        "POST", "/v1/files", files={"file": (name, data, content_type)}, data={"purpose": purpose}
    )


async def test_an_upload_is_stored_and_fetched_through_a_signed_link(a, login, anonymous):
    admin = await login(a, "admin")
    uploaded = await upload(admin)
    assert uploaded.status_code == 201
    record = uploaded.json()
    assert record["size_bytes"] == len(PDF) and record["content_type"] == "application/pdf"
    link = (await admin.request("GET", f"/v1/files/{record['id']}/url")).json()
    assert a.id not in link["url"]  # the workspace is inside the signed token, not in plain text
    fetched = await anonymous.request("GET", link["url"])
    assert fetched.status_code == 200
    assert fetched.content == PDF
    assert fetched.headers["content-type"] == "application/pdf"
    assert fetched.headers["x-content-type-options"] == "nosniff"
    assert "attachment" in fetched.headers["content-disposition"]


async def test_a_file_from_one_workspace_cannot_be_fetched_from_another(a, b, login):
    mine = (await upload(await login(a, "admin"))).json()
    other = await login(b, "admin")
    assert (await other.request("GET", f"/v1/files/{mine['id']}/url")).status_code == 404


async def test_an_expired_or_altered_link_is_refused(a, clock, login, anonymous):
    admin = await login(a, "admin")
    record = (await upload(admin)).json()
    url = (await admin.request("GET", f"/v1/files/{record['id']}/url")).json()["url"]
    altered = url[:-3] + ("AAA" if not url.endswith("AAA") else "BBB")
    assert (await anonymous.request("GET", altered)).status_code == 403
    clock.advance(minutes=6)
    expired = await anonymous.request("GET", url)
    assert expired.status_code == 403
    assert expired.json()["message"] == "the link has expired"


async def test_a_link_for_one_file_does_not_open_another(a, login, anonymous):
    admin = await login(a, "admin")
    first = (await upload(admin)).json()
    second = (await upload(admin, name="other.pdf")).json()
    url = (await admin.request("GET", f"/v1/files/{first['id']}/url")).json()["url"]
    swapped = url.replace(first["id"], second["id"])
    assert (await anonymous.request("GET", swapped)).status_code == 403


async def test_type_content_and_size_are_checked(a, login, monkeypatch):
    admin = await login(a, "admin")
    assert (await upload(admin, b"hello", "notes.txt", "text/plain")).status_code == 422
    mismatch = await upload(admin, PNG, "fake.pdf", "application/pdf")
    assert mismatch.status_code == 422
    assert mismatch.json()["message"] == "the file's content is not application/pdf"
    assert (await upload(admin, purpose="anything")).status_code == 422
    small = files.Purpose(frozenset({"application/pdf"}), 10)
    monkeypatch.setitem(files.PURPOSES, "material", small)
    assert (await upload(admin)).status_code == 422


async def test_stored_files_are_private_to_their_owner(a, crm, login):
    admin = await login(a, "admin")
    record = (await upload(admin)).json()
    path = crm.app.state.storage._path(f"{a.id}/{record['id']}")
    assert path.read_bytes() == PDF
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    assert oct(path.parent.stat().st_mode & 0o777) == "0o700"
