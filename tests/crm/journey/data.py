"""Synthetic people and the Grandstand project files the journey runs on.

The phone numbers are made up and are never dialled or messaged: the fakes stand in for both
the voice worker and WhatsApp.
"""

import json
from dataclasses import dataclass
from datetime import date, datetime
from functools import cache
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from policy_plane.loader import load_project
from policy_plane.models import Project, TenantPolicy
from policy_plane.script import answers, opening

ROOT = Path(__file__).resolve().parents[3]
PROJECT_DIR = ROOT / "projects/ats-homekraft/grandstand"
TENANT_FILE = PROJECT_DIR.parent / "tenant.yaml"
TIMEZONE = ZoneInfo("Asia/Kolkata")

# A Monday morning. Grandstand's prices were last confirmed on 15 September and may be quoted
# for 30 days, so every call in the journey is within the window.
JOURNEY_START = datetime(2026, 10, 5, 11, 0, tzinfo=TIMEZONE)
VISIT_AT = datetime(2026, 10, 11, 11, 0, tzinfo=TIMEZONE)  # the Sunday the customer asks for

BROCHURE_PDF = b"%PDF-1.4\n% Synthetic test brochure, not a real document.\n%%EOF\n"


@dataclass(frozen=True)
class Person:
    name: str
    phone: str


MEENA = Person("Meena Iyer", "+919000000001")  # enquires through a Meta ad form
ROHAN = Person("Rohan", "+919000000002")  # writes first, from a Click-to-WhatsApp ad


def jsonable(document: dict) -> dict:
    """A YAML document as JSON carries it: dates become ISO strings."""
    return json.loads(json.dumps(document, default=str))


def project_document() -> dict:
    return jsonable(yaml.safe_load((PROJECT_DIR / "project.yaml").read_text()))


def playbook_document() -> dict:
    return jsonable(yaml.safe_load(TENANT_FILE.read_text()))


@cache
def _grandstand() -> tuple[TenantPolicy, Project]:
    return load_project(PROJECT_DIR)


def price_answer(today: date) -> str:
    """The price line a call on `today` may say, as the policy plane compiles it."""
    tenant, project = _grandstand()
    return answers(project, tenant, today)["price"]


def standard_opening(call: str, now: datetime) -> str:
    """How a call of this type opens when nothing about the lead changes it."""
    tenant, project = _grandstand()
    return opening(project, tenant, now, call)
