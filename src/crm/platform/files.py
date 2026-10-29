"""Files (task 1.8): uploads, private storage, and short-lived signed download links.

Files live in a private folder (`CRM_FILES_DIR`), one subfolder per workspace, behind the
`Storage` interface so object storage can replace it once hosted. A download link is signed
with `CRM_SIGNING_KEY`; the signed token names the workspace, the file and the expiry, so the
workspace never appears in plain text in the URL.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

from fastapi import APIRouter, Form, Response, UploadFile
from fastapi.responses import Response as RawResponse

from ..db import set_tenant
from .context import CrmRoute, Ctx, access
from .errors import ApiError, forbidden, invalid, not_found
from .models import File

LINK_LIFETIME = timedelta(minutes=5)
CHUNK = 1024 * 1024
MB = 1024 * 1024

router = APIRouter(route_class=CrmRoute)


def _starts(*prefixes: bytes):
    return lambda head: any(head.startswith(p) for p in prefixes)


def _text(head: bytes) -> bool:
    return b"\x00" not in head


SNIFF = {
    "application/pdf": _starts(b"%PDF-"),
    "image/png": _starts(b"\x89PNG\r\n\x1a\n"),
    "image/jpeg": _starts(b"\xff\xd8\xff"),
    "image/webp": lambda head: head[:4] == b"RIFF" and head[8:12] == b"WEBP",
    "text/csv": _text,
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": _starts(b"PK\x03\x04"),
    "audio/ogg": _starts(b"OggS"),
    "audio/mpeg": _starts(b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"),
    "video/mp4": lambda head: head[4:8] == b"ftyp",
}


@dataclass(frozen=True)
class Purpose:
    types: frozenset[str]
    max_bytes: int


# What a file may be, by what it is for.
PURPOSES = {
    "material": Purpose(frozenset({"application/pdf", "image/jpeg", "image/png"}), 25 * MB),
    "import": Purpose(
        frozenset(
            {"text/csv", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
        ),
        10 * MB,
    ),
    "media": Purpose(
        frozenset(
            {
                "image/jpeg",
                "image/png",
                "image/webp",
                "audio/ogg",
                "audio/mpeg",
                "video/mp4",
                "application/pdf",
            }
        ),
        16 * MB,
    ),
}


class Storage(Protocol):
    async def put(self, key: str, data: bytes) -> None: ...

    async def get(self, key: str) -> bytes: ...


class LocalStorage:
    """A private folder: owner-only permissions, written atomically."""

    def __init__(self, root: str | Path):
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root.resolve() not in path.parents:
            raise ValueError("storage key escapes the storage folder")
        return path

    async def put(self, key: str, data: bytes) -> None:
        def write() -> None:
            path = self._path(key)
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            temporary = path.with_suffix(".partial")
            with open(temporary, "wb", opener=lambda p, f: os.open(p, f, 0o600)) as out:
                out.write(data)
            temporary.replace(path)

        await asyncio.to_thread(write)

    async def get(self, key: str) -> bytes:
        return await asyncio.to_thread(self._path(key).read_bytes)


def file_record(file: File) -> dict:
    return {
        "id": file.id,
        "original_name": file.original_name,
        "content_type": file.content_type,
        "size_bytes": file.size_bytes,
        "sha256": file.sha256,
        "purpose": file.purpose,
        "created_at": file.created_at,
    }


def safe_name(name: str | None) -> str:
    base = os.path.basename(name or "") or "file"
    return re.sub(r"[^\w.\- ]", "_", base)[:200]


@router.post("/files", status_code=201)
@access("member")
async def upload(ctx: Ctx, file: UploadFile, purpose: str = Form()):
    rule = PURPOSES.get(purpose)
    if rule is None:
        raise invalid("purpose", f"one of {', '.join(sorted(PURPOSES))}")
    content_type = (file.content_type or "").split(";")[0].strip().lower()
    if content_type not in rule.types:
        raise invalid("file", f"a {purpose} file must be one of {', '.join(sorted(rule.types))}")
    data = bytearray()
    while chunk := await file.read(CHUNK):
        data += chunk
        if len(data) > rule.max_bytes:
            raise invalid("file", f"a {purpose} file is at most {rule.max_bytes // MB} MB")
    if not data:
        raise invalid("file", "the file is empty")
    if not SNIFF[content_type](bytes(data[:64])):
        raise invalid("file", f"the file's content is not {content_type}")
    record = File(
        id=uuid.uuid4(),
        created_at=ctx.now(),
        tenant_id=ctx.tenant_id,
        storage_key="",
        original_name=safe_name(file.filename),
        content_type=content_type,
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        purpose=purpose,
        created_by=ctx.user_id,
    )
    record.storage_key = f"{ctx.tenant_id}/{record.id}"
    ctx.db.add(record)
    await ctx.db.flush()
    await ctx.request.app.state.storage.put(record.storage_key, bytes(data))
    await ctx.audit("file.uploaded", "file", record.id, after=file_record(record))
    return file_record(record)


def _sign(key: str, message: bytes) -> str:
    digest = hmac.new(key.encode(), message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def sign_link(key: str, tenant_id: uuid.UUID, file_id: uuid.UUID, expires: datetime) -> str:
    claims = json.dumps(
        {"t": str(tenant_id), "f": str(file_id), "e": int(expires.timestamp())},
        separators=(",", ":"),
    ).encode()
    body = base64.urlsafe_b64encode(claims).decode().rstrip("=")
    return f"{body}.{_sign(key, body.encode())}"


def read_link(key: str, token: str, now: datetime) -> tuple[uuid.UUID, uuid.UUID]:
    """The workspace and file a valid, unexpired link names; anything else is refused."""
    try:
        body, signature = token.split(".")
        if not hmac.compare_digest(signature, _sign(key, body.encode())):
            raise ValueError
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        tenant_id, file_id = uuid.UUID(claims["t"]), uuid.UUID(claims["f"])
        expires = datetime.fromtimestamp(int(claims["e"]), UTC)
    except (ValueError, KeyError, TypeError) as error:
        raise forbidden("the link is not valid") from error
    if expires <= now:
        raise forbidden("the link has expired")
    return tenant_id, file_id


@router.get("/files/{file_id}/url")
@access("member")
async def download_link(file_id: uuid.UUID, ctx: Ctx):
    if await ctx.db.get(File, file_id) is None:
        raise not_found("file")
    expires = ctx.now() + LINK_LIFETIME
    token = sign_link(ctx.settings.signing_key, ctx.tenant_id, file_id, expires)
    return {"url": f"/v1/files/{file_id}/content?token={token}", "expires_at": expires}


@router.get("/files/{file_id}/content")
@access(public=True)
async def download(file_id: uuid.UUID, token: str, ctx: Ctx) -> Response:
    tenant_id, signed_file = read_link(ctx.settings.signing_key, token, ctx.now())
    if signed_file != file_id:
        raise forbidden("the link is not valid")
    await set_tenant(ctx.db, tenant_id)
    record = await ctx.db.get(File, file_id)
    if record is None:
        raise not_found("file")
    try:
        data = await ctx.request.app.state.storage.get(record.storage_key)
    except FileNotFoundError as error:
        raise ApiError("NOT_FOUND", "the file's content is missing") from error
    return RawResponse(
        data,
        media_type=record.content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{record.original_name}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )
