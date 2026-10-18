"""What a journey step raises when the backend cannot take it further yet.

A step is marked to expect `JourneyIncomplete` and nothing else, so an error in this kit or a
crash in the backend still fails the test run.
"""

import json
from datetime import UTC, datetime

import pytest


class JourneyIncomplete(Exception):
    """The journey cannot get further because part of the backend is not built yet."""


class NotYetBuilt(JourneyIncomplete):
    """A piece of the backend, or a behaviour a step relies on, does not exist yet."""


class RouteMissing(JourneyIncomplete):
    def __init__(self, method: str, path: str):
        super().__init__(f"{method} {path} does not exist")


class UnexpectedResponse(JourneyIncomplete):
    def __init__(self, method: str, path: str, status: int, body: object):
        text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
        super().__init__(f"{method} {path} answered {status}: {text[:300]}")


def journey_step(phase: int):
    """Expect a step to fail as not yet built until `phase` is done.

    Remove the mark in the task that makes the step pass. The mark is strict, so a step that
    starts passing before then is reported.
    """
    return pytest.mark.xfail(
        strict=True, raises=JourneyIncomplete, reason=f"built in phase {phase}"
    )


def check(condition: object, expected: str) -> None:
    """A behaviour the step needs; until the backend has it, the step stops here."""
    if not condition:
        raise NotYetBuilt(expected)


def field(value: object, path: str) -> object:
    """`value["a"]["b"]` for the path "a.b"; a missing key means the backend lacks it."""
    for key in path.split("."):
        if not isinstance(value, dict) or key not in value:
            raise NotYetBuilt(f"the response has no {path!r}")
        value = value[key]
    return value


def items_of(value: object) -> list:
    """The records of a list response, which is either a page or a plain list."""
    if isinstance(value, list):
        return value
    records = field(value, "items")
    check(isinstance(records, list), "a list response whose 'items' is a list")
    return records


def find(records: list, what: str, **match: object) -> dict:
    """The first record whose dotted fields equal `match`."""
    for record in records:
        if all(_get(record, path) == expected for path, expected in match.items()):
            return record
    raise NotYetBuilt(f"{what} ({match})")


def _get(record: object, path: str) -> object:
    for key in path.replace("__", ".").split("."):
        if not isinstance(record, dict):
            return None
        record = record.get(key)
    return record


def iso(moment: datetime) -> str:
    """A time as the API carries it: ISO 8601 in UTC, ending in Z."""
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")
