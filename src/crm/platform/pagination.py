"""Cursor pagination: `?limit=&cursor=`, answered with {"items": [...], "next_cursor": ...}.

Cursors are opaque to clients: the sort values of the last row, base64-encoded.
"""

import base64
import json
from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy import Select, tuple_

from .errors import invalid

DEFAULT_LIMIT, MAX_LIMIT = 50, 200

Key = tuple[Any, Callable[[str], Any]]  # a column, and how to read its value back from a cursor


def encode(values: Sequence[object]) -> str:
    raw = json.dumps([str(v) for v in values]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode(cursor: str, keys: Sequence[Key]) -> list[Any]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        values = json.loads(base64.urlsafe_b64decode(padded))
        if not isinstance(values, list) or len(values) != len(keys):
            raise ValueError
        return [parse(value) for (_, parse), value in zip(keys, values, strict=True)]
    except ValueError as error:
        raise invalid("cursor", "the cursor is not one this list gave out") from error


def keyset(stmt: Select, keys: Sequence[Key], *, descending: bool, cursor: str | None) -> Select:
    """Order by the keys and, with a cursor, start after the row it names."""
    columns = [column for column, _ in keys]
    if cursor:
        after = decode(cursor, keys)
        row, mark = tuple_(*columns), tuple_(*after)
        stmt = stmt.where(row < mark if descending else row > mark)
    order = [column.desc() if descending else column.asc() for column in columns]
    return stmt.order_by(*order)


def page(rows: Sequence[Any], limit: int, cursor_of: Callable[[Any], Sequence[object]], item):
    """Turn up to `limit + 1` rows into one page."""
    more = len(rows) > limit
    rows = rows[:limit]
    return {
        "items": [item(row) for row in rows],
        "next_cursor": encode(cursor_of(rows[-1])) if more and rows else None,
    }
