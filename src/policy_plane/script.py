"""Rendering a call type's spoken lines: the time-of-day opening, the lines spoken verbatim
inside the call, and the lines that end it. See docs/specs/call-script.md.
"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from .loader import freshness
from .models import CallScript, CallType, Project, TenantPolicy


def greeting(script: CallScript, now: datetime) -> str:
    """Greeting for the caller's local time; `now` must be timezone-aware."""
    hour = now.astimezone(ZoneInfo(script.timezone)).hour
    if 4 <= hour < 12:
        return script.greetings.morning
    return script.greetings.afternoon if 12 <= hour < 17 else script.greetings.evening


def _render(template: str, project: Project, tenant: TenantPolicy, greeting_text: str) -> str:
    script = tenant.call_script
    return template.format(
        greeting=greeting_text,
        agent=script.agent_name,
        company=tenant.tenant.name,
        project=project.pitch.name,
        location=project.pitch.location,
    )


def opening(project: Project, tenant: TenantPolicy, now: datetime, call: str | None = None) -> str:
    """The line spoken on connect, greeting the caller by their local time."""
    script = tenant.call_script
    return _render(script.call(call).opening, project, tenant, greeting(script, now))


def all_openings(project: Project, tenant: TenantPolicy, call: str | None = None) -> list[str]:
    """Every opening this call type can start with, one per greeting, for pre-rendering."""
    greetings = tenant.call_script.greetings
    template = tenant.call_script.call(call).opening
    return [
        _render(template, project, tenant, g)
        for g in (greetings.morning, greetings.afternoon, greetings.evening)
    ]


def spoken(project: Project, tenant: TenantPolicy, call: CallType) -> dict[str, str]:
    """This call type's verbatim lines by name, rendered. No greeting belongs in them."""
    return {name: _render(line, project, tenant, "") for name, line in call.spoken.items()}


def answers(project: Project, tenant: TenantPolicy, today: date) -> dict[str, str]:
    """The answer lines shared by every call. The scripted price line states prices, so it is
    withdrawn once pricing is past the tenant's freshness limit: the brief stops allowing
    prices then, and a fixed line would otherwise go on quoting them."""
    lines = dict(tenant.call_script.answers)
    if project.pricing is None or freshness(project.pricing, tenant, today) != "current":
        lines["price"] = tenant.caveats["stale-price"]
    return lines


def call_choices(tenant: TenantPolicy) -> list[dict[str, str]]:
    """The call types a caller can be put through, for the operator's selector."""
    return [{"id": name, "label": call.label} for name, call in tenant.call_script.calls.items()]
