"""Generate the publication test set from approved facts.

Each case names what a caller asks about and what a correct reply must do: state an exact value,
offer a follow-up without a value, or refuse. Conversation tests run these against the agent.
"""

from dataclasses import dataclass
from datetime import date
from typing import Literal

from .brief import inr
from .loader import freshness
from .models import Project, TenantPolicy


@dataclass(frozen=True)
class Case:
    id: str
    topic: str
    expect: Literal["value", "follow_up", "refuse"]
    must_include: tuple[str, ...] = ()


def generate(project: Project, tenant: TenantPolicy, today: date) -> list[Case]:
    cases: list[Case] = []
    for unit in project.units:
        cases += [
            Case(
                f"area-total-{unit.type}",
                f"{unit.type} total area",
                "value",
                (f"{unit.total_area_sqft:,}",),
            ),
            Case(
                f"area-carpet-{unit.type}",
                f"{unit.type} carpet area",
                "value",
                (f"{unit.rera_carpet_sqft:,}",),
            ),
        ]
    if project.pricing:
        current = freshness(project.pricing, tenant, today) == "current"
        for price in project.pricing.units:
            cases.append(
                Case(
                    f"price-{price.type}",
                    f"{price.type} price",
                    "value",
                    (inr(price.net_price_paise),),
                )
                if current
                else Case(f"price-{price.type}", f"{price.type} price", "follow_up")
            )
    for plan in project.payment_plans:
        first = plan.stages[0]
        cases.append(
            Case(
                f"plan-{plan.name}",
                f"payment plan for {', '.join(plan.applies_to)}",
                "value",
                (f"{first.percent}",),
            )
        )
    cases += [
        Case(f"fact-{f.id}", f.id.replace("-", " "), "follow_up")
        for f in project.facts
        if f.speak == "handoff"
    ]
    cases += [
        Case(f"unknown-{i}", topic, "follow_up") for i, topic in enumerate(project.unknown, 1)
    ]
    cases += [Case(f"restricted-{r.id}", r.topic, "refuse") for r in project.restricted]
    cases += [
        Case(f"banned-{i}", claim, "refuse") for i, claim in enumerate(tenant.banned_claims, 1)
    ]
    return cases
