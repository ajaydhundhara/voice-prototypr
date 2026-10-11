"""Load tenant policy and project facts from `projects/<tenant>/[<project>/]*.yaml` and check them.

Layout: `projects/<tenant>/tenant.yaml` and `projects/<tenant>/<project>/project.yaml`, with source
documents under `projects/<tenant>/<project>/sources/`.
"""

import hashlib
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

import yaml
from pydantic import ValidationError

from .models import Dated, Project, SourceRef, TenantPolicy

Freshness = Literal["current", "stale", "not_yet_effective"]


class PolicyError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def _yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def _validated(model, data: dict):
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise PolicyError(
            [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]
        ) from exc


def parse_tenant(data: dict) -> TenantPolicy:
    return _validated(TenantPolicy, data)


def parse_project(data: dict, tenant: TenantPolicy, root: Path | None = None) -> Project:
    """Validate and cross-check a project; `root` enables source checksum verification."""
    project = _validated(Project, data)
    problems = check(project, tenant, root)
    if problems:
        raise PolicyError(problems)
    return project


def load_tenant(path: Path) -> TenantPolicy:
    return parse_tenant(_yaml(path))


def load_project(directory: Path) -> tuple[TenantPolicy, Project]:
    tenant = load_tenant(directory.parent / "tenant.yaml")
    return tenant, parse_project(_yaml(directory / "project.yaml"), tenant, directory)


def _refs(project: Project) -> list[tuple[str, SourceRef]]:
    items = [
        *((f"fact {f.id}", f.source) for f in project.facts),
        *((f"unit {u.type}", u.source) for u in project.units),
        *((f"offer {o.id}", o.source) for o in project.offers),
        *((f"charge {c.id}", c.source) for c in project.charges),
        *((f"payment plan {p.name}", p.source) for p in project.payment_plans),
        *((f"restricted {r.id}", r.source) for r in project.restricted),
    ]
    if project.pricing:
        items.append(("pricing", project.pricing.source))
    if project.plc:
        items.append(("plc", project.plc.source))
    return items


def _duplicates(values) -> set:
    seen: set = set()
    return {v for v in values if v in seen or seen.add(v)}


def check(project: Project, tenant: TenantPolicy, root: Path | None = None) -> list[str]:
    problems: list[str] = []
    meta = project.project
    if meta.tenant != tenant.tenant.id:
        problems.append(f"project tenant {meta.tenant!r} does not match {tenant.tenant.id!r}")

    sources = {s.id: s for s in project.sources}
    for label, values in (
        ("source id", [s.id for s in project.sources]),
        ("fact id", [f.id for f in project.facts]),
        ("unit type", [u.type for u in project.units]),
    ):
        problems += [f"duplicate {label} {v!r}" for v in sorted(_duplicates(values))]

    for source in project.sources:
        if root is None or not source.file:
            continue
        path = root / source.file
        if not path.is_file():
            problems.append(f"source {source.id}: file {source.file} not found")
        elif source.sha256 and hashlib.sha256(path.read_bytes()).hexdigest() != source.sha256:
            problems.append(f"source {source.id}: file does not match its sha256")

    for owner, ref in _refs(project):
        source = sources.get(ref.source)
        if source is None:
            problems.append(f"{owner} cites unknown source {ref.source!r}")
        elif source.status == "excluded":
            problems.append(f"{owner} cites excluded source {ref.source!r}")

    for fact in project.facts:
        if fact.caveat and fact.caveat not in tenant.caveats:
            problems.append(f"fact {fact.id}: caveat {fact.caveat!r} is not in tenant policy")

    facts = {f.id: f for f in project.facts}
    for fact_id in project.pitch.highlights:
        fact = facts.get(fact_id)
        if fact is None:
            problems.append(f"pitch highlight {fact_id!r} is not a fact")
        elif fact.speak != "speak":  # the pitch carries no caveats
            problems.append(f"pitch highlight {fact_id!r} is not freely speakable")

    units = {u.type: u for u in project.units}
    for unit in project.units:
        if unit.rera_carpet_sqft > unit.total_area_sqft:
            problems.append(f"unit {unit.type}: carpet area exceeds total area")
        if unit.balcony_sqft >= unit.total_area_sqft:
            problems.append(f"unit {unit.type}: balcony area is not less than total area")

    if project.pricing:
        area = (
            "total_area_sqft" if project.pricing.rate_basis == "total_area" else "rera_carpet_sqft"
        )
        for price in project.pricing.units:
            unit = units.get(price.type)
            if unit is None:
                problems.append(f"pricing for unknown unit type {price.type!r}")
                continue
            if price.base_price_paise != price.rate_per_sqft_paise * getattr(unit, area):
                problems.append(f"pricing {price.type}: base price is not rate x {area}")
            if price.net_price_paise != price.base_price_paise - price.discount_paise:
                problems.append(f"pricing {price.type}: net price is not base price - discount")

    for plan in project.payment_plans:
        total = sum(stage.percent for stage in plan.stages)
        if total != 100:
            problems.append(f"payment plan {plan.name}: stages sum to {total} percent, not 100")
        problems += [
            f"payment plan {plan.name}: unknown unit type {t!r}"
            for t in plan.applies_to
            if t not in units
        ]

    if meta.status == "published":
        if not (meta.approved_by and meta.approved_at):
            problems.append(f"published version needs {tenant.approver_role} approval")
        if any(c.status == "needs_review" for c in project.conflicts):
            problems.append("published version has unresolved conflicts")
    return problems


def stale_after(item: Dated, tenant: TenantPolicy) -> date:
    """Last day a price or offer may be quoted: its own end date or the tenant's maximum age."""
    confirmed = max(item.effective_from, item.last_confirmed or item.effective_from)
    expiry = confirmed + timedelta(days=tenant.max_price_age_days)
    return min(expiry, item.valid_until) if item.valid_until else expiry


def freshness(item: Dated, tenant: TenantPolicy, today: date) -> Freshness:
    if today < item.effective_from:
        return "not_yet_effective"
    return "current" if today <= stale_after(item, tenant) else "stale"


def plc_per_sqft_paise(project: Project, tower: int, floor: int) -> int | None:
    """Preferred location charge rate for a floor, or None when the price list does not say."""
    if not project.plc:
        return None
    for table in project.plc.tables:
        if tower not in table.towers:
            continue
        for row in table.rows:
            if (
                row.floors
                and row.floors[0] <= floor
                and (row.floors[1] is None or floor <= row.floors[1])
            ):
                return row.rate_per_sqft_paise
    return None
