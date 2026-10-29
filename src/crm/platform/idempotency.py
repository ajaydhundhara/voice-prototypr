"""Idempotency keys (task 1.4).

A write carries an `Idempotency-Key`. The key is recorded in the write's own transaction, so a
concurrent repeat waits on it: if the first commits, the repeat gets its stored answer; if the
first fails, the repeat runs. The same key with a different request is IDEMPOTENCY_CONFLICT.

A response may put one-time secrets, such as an invitation link, under a top-level "secret"
key. That part is never stored; a replay omits it and says so in `X-Secret-Omitted`.
"""

import hashlib
import json
import re
from datetime import timedelta

from fastapi.responses import JSONResponse
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from .errors import ApiError, invalid
from .models import IdempotencyKey

KEEP_FOR = timedelta(hours=24)
MAX_KEY_LENGTH = 200
_BOUNDARY = re.compile(r'boundary="?([^";]+)"?')


async def request_hash(request) -> str:
    body = await request.body()
    # A browser retrying a multipart upload picks a new boundary; it is not part of the request.
    boundary = _BOUNDARY.search(request.headers.get("content-type", ""))
    if boundary:
        body = body.replace(boundary.group(1).encode(), b"BOUNDARY")
    head = f"{request.method} {request.url.path}?{request.url.query}\n".encode()
    return hashlib.sha256(head + body).hexdigest()


async def begin(ctx):
    """Record the key. Returns (key row id, None) to go ahead, or (None, response) to replay."""
    key = ctx.request.headers.get("idempotency-key", "")
    if not key or len(key) > MAX_KEY_LENGTH:
        raise invalid("Idempotency-Key", "a write needs an Idempotency-Key header (1-200 chars)")
    digest = await request_hash(ctx.request)
    now = ctx.now()
    values = dict(
        tenant_id=ctx.tenant_id,
        created_at=now,
        key=key,
        actor_type=ctx.actor.type,
        actor_id=ctx.user_id,
        method=ctx.request.method,
        path=ctx.request.url.path,
        request_hash=digest,
        expires_at=now + KEEP_FOR,
    )
    key_id = (
        await ctx.db.execute(
            insert(IdempotencyKey)
            .values(**values)
            .on_conflict_do_nothing(index_elements=["tenant_id", "actor_id", "key"])
            .returning(IdempotencyKey.id)
        )
    ).scalar_one_or_none()
    if key_id is not None:
        return key_id, None

    existing = (
        await ctx.db.execute(
            select(IdempotencyKey).where(
                IdempotencyKey.actor_id == ctx.user_id, IdempotencyKey.key == key
            )
        )
    ).scalar_one()
    if existing.expires_at <= now:
        # An expired key is free to use again.
        await ctx.db.execute(
            update(IdempotencyKey)
            .where(IdempotencyKey.id == existing.id)
            .values(
                **{k: v for k, v in values.items() if k not in ("tenant_id", "key")},
                response_status=None,
                response_body=None,
                completed_at=None,
            )
        )
        return existing.id, None
    if existing.request_hash != digest:
        raise ApiError("IDEMPOTENCY_CONFLICT", "this key was used for a different request")
    if existing.completed_at is None:
        raise ApiError(
            "IDEMPOTENCY_CONFLICT",
            "the first request with this key is still running",
            retryable=True,
            headers={"Retry-After": "1"},
        )
    headers = {"Idempotent-Replay": "true"}
    if (existing.response_body or {}).get("__secret_omitted__"):
        headers["X-Secret-Omitted"] = "true"
    body = {k: v for k, v in (existing.response_body or {}).items() if k != "__secret_omitted__"}
    return None, JSONResponse(body, status_code=existing.response_status, headers=headers)


async def finish(ctx, key_id, response) -> None:
    try:
        stored = json.loads(response.body) if response.body else {}
    except (AttributeError, ValueError):
        stored = {}
    if isinstance(stored, dict) and "secret" in stored:
        stored = {k: v for k, v in stored.items() if k != "secret"} | {"__secret_omitted__": True}
    await ctx.db.execute(
        update(IdempotencyKey)
        .where(IdempotencyKey.id == key_id)
        .values(
            response_status=response.status_code,
            response_body=stored if isinstance(stored, dict) else {"items": stored},
            completed_at=ctx.now(),
        )
    )
