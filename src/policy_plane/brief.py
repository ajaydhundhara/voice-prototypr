"""Render the per-call project brief: the only project knowledge the reply model sees."""

from datetime import date

from .loader import freshness, stale_after
from .models import Project, TenantPolicy


def inr(paise: int) -> str:
    """Indian digit grouping, for example 31875000 rupees -> 'Rs 3,18,75,000'."""
    rupees, rest = divmod(paise, 100)
    digits = str(rupees)
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        head, group = head[:-2], head[-2:]
        groups.insert(0, group)
    text = ",".join(filter(None, [head, *groups, tail]))
    return f"Rs {text}" + (f".{rest:02d}" if rest else "")


def inr_words(paise: int) -> str:
    """Spoken Hinglish form, for example 31875000 rupees -> '3 crore 18 lakh 75 hazaar rupaye'."""
    crore, rest = divmod(paise // 100, 10**7)
    lakh, rest = divmod(rest, 10**5)
    hazaar, rest = divmod(rest, 1000)
    parts = [
        f"{n} {word}" for n, word in ((crore, "crore"), (lakh, "lakh"), (hazaar, "hazaar")) if n
    ]
    return " ".join([*parts, *([str(rest)] if rest else [])] or ["0"]) + " rupaye"


def amount(paise: int) -> str:
    return f'{inr(paise)}, spoken "{inr_words(paise)}"'


def render_brief(project: Project, tenant: TenantPolicy, today: date) -> str:
    meta, caveats = project.project, tenant.caveats
    lines = [
        f"PROJECT: {meta.name}" + (f" ({meta.phase})" if meta.phase else ""),
        f"Facts version {meta.version}, tenant policy version {tenant.version}.",
        "State only facts listed here. Keep every number exactly; use the spoken form if given.",
        "Never swap total area and RERA carpet area.",
        "For anything not listed, offer a follow-up from the sales team.",
        "",
        "FACTS",
    ]
    for fact in project.facts:
        if fact.speak == "speak":
            lines.append(f"- {fact.text}")
        elif fact.speak == "speak_with_caveat":
            lines.append(f"- {fact.text} Always add: {caveats[fact.caveat]}")

    if project.units:
        lines += ["", "UNITS"]
        lines += [
            f"- {u.type}: total area {u.total_area_sqft:,} sq ft; RERA carpet area "
            f"{u.rera_carpet_sqft:,} sq ft; balcony {u.balcony_sqft:,} sq ft."
            for u in project.units
        ]

    if project.pricing:
        pricing = project.pricing
        if freshness(pricing, tenant, today) == "current":
            basis = "total area" if pricing.rate_basis == "total_area" else "RERA carpet area"
            lines += ["", f"PRICES (quote until {stale_after(pricing, tenant).isoformat()})"]
            for p in pricing.units:
                rate = (p.rate_per_sqft_paise * p.net_price_paise) // p.base_price_paise
                parts = [
                    f"price {amount(p.net_price_paise)}",
                    f"per sq ft of {basis} {amount(rate)}",
                    *(
                        [f"after a discount of {amount(p.discount_paise)}"]
                        if p.discount_paise
                        else []
                    ),
                    *([f"includes {', '.join(p.includes)}"] if p.includes else []),
                ]
                lines.append(f"- {p.type}: {'; '.join(parts)}.")
            lines.append(f"- Always add: {caveats['price-exclusions']}")
            lines.append(f"- Excluded from these prices: {', '.join(pricing.excludes)}.")
        else:
            lines += ["", "PRICES", f"- Do not quote any price. Say: {caveats['stale-price']}"]

    current_offers = [o for o in project.offers if freshness(o, tenant, today) == "current"]
    if current_offers:
        lines += ["", "OFFERS"] + [f"- {o.text}" for o in current_offers]

    if project.charges:
        lines += ["", "OTHER CHARGES"] + [f"- {c.text}" for c in project.charges]
    if project.plc:
        lines += [
            "",
            "PREFERRED LOCATION CHARGES",
            "- They depend on tower, floor and corner position. Do not quote a figure;",
            "  offer a follow-up from the sales team.",
        ]

    if project.payment_plans:
        lines += ["", "PAYMENT PLANS"]
        for plan in project.payment_plans:
            stages = "; ".join(f"{s.stage} {s.percent}%" for s in plan.stages)
            lines.append(f"- {plan.name} ({', '.join(plan.applies_to)}): {stages}.")

    handoff = [f.id.replace("-", " ") for f in project.facts if f.speak == "handoff"]
    lines += [
        "",
        "FOLLOW-UP ONLY (acknowledge, do not give a value, offer the sales team)",
        *(f"- {topic}" for topic in [*handoff, *project.unknown]),
        *(f"- {trigger}" for trigger in tenant.handoff_triggers),
        "",
        "NEVER SAY",
        *(
            f"- {r.topic}" + (f". Say instead: {r.redirect}" if r.redirect else "")
            for r in project.restricted
        ),
        *(f"- {claim}" for claim in tenant.banned_claims),
    ]
    return "\n".join(lines)
