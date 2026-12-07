"""Typed tenant policy (tenant-policy/v1) and project facts (project-facts/v1).

Authoring files state money in whole rupees; models hold integer paise. Source references are
written "<source id>@<pages>", for example "opp-doc@3", "opp-doc@4-6" or "opp-doc@3,8".
"""

import re
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

Speak = Literal["speak", "speak_with_caveat", "handoff", "never"]


def _paise(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("amount must be a non-negative whole number of rupees")
    return value * 100


def _ref(value: object) -> object:
    if not isinstance(value, str):
        return value
    source, _, pages = value.partition("@")
    numbers: list[int] = []
    for part in filter(None, pages.split(",")):
        start, _, end = part.partition("-")
        numbers.extend(range(int(start), int(end or start) + 1))
    return {"source": source, "pages": tuple(numbers)}


Paise = Annotated[int, BeforeValidator(_paise)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class SourceRef(Model):
    source: str = Field(min_length=1)
    pages: tuple[int, ...] = ()


Ref = Annotated[SourceRef, BeforeValidator(_ref)]


class Source(Model):
    id: str
    kind: Literal["regulatory", "commercial", "brochure", "marketing_message"]
    rank: int = Field(ge=1, le=4)
    title: str
    file: str | None = None
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    effective_from: date | None = None
    status: Literal["active", "excluded"] = "active"
    note: str | None = None


class Fact(Model):
    id: str
    domain: Literal["identity", "location", "connectivity", "development", "amenities"]
    text: str
    source: Ref
    speak: Speak = "speak"
    caveat: str | None = None
    status: Literal["current", "under_construction", "proposed"] = "current"

    @model_validator(mode="after")
    def caveat_matches_policy(self):
        if (self.speak == "speak_with_caveat") != (self.caveat is not None):
            raise ValueError("a caveat is required exactly when speak is speak_with_caveat")
        if self.status != "current" and self.speak != "speak_with_caveat":
            raise ValueError("non-current infrastructure must be spoken with a caveat")
        return self


class Unit(Model):
    type: str
    total_area_sqft: int = Field(gt=0)
    rera_carpet_sqft: int = Field(gt=0)
    balcony_sqft: int = Field(default=0, ge=0)
    source: Ref


class UnitPrice(Model):
    type: str
    rate_per_sqft_paise: Paise = Field(alias="rate_per_sqft")
    base_price_paise: Paise = Field(alias="base_price")
    discount_paise: Paise = Field(default=0, alias="discount")
    net_price_paise: Paise = Field(alias="net_price")
    includes: tuple[str, ...] = ()


class Dated(Model):
    effective_from: date
    valid_until: date | None = None
    last_confirmed: date | None = None


class Pricing(Dated):
    source: Ref
    rate_basis: Literal["total_area", "rera_carpet"]
    excludes: tuple[str, ...]
    units: tuple[UnitPrice, ...]


class Offer(Dated):
    id: str
    text: str
    source: Ref


class Charge(Model):
    id: str
    text: str
    amount_paise: Paise | None = Field(default=None, alias="amount")
    per: str | None = None
    source: Ref


class PlcRow(Model):
    label: str | None = None
    floors: tuple[int, int | None] | None = None
    rate_per_sqft_paise: Paise = Field(alias="rate_per_sqft")

    @model_validator(mode="after")
    def label_or_floors(self):
        if (self.label is None) == (self.floors is None):
            raise ValueError("a PLC row has either a label or a floor range")
        if self.floors and self.floors[1] is not None and self.floors[1] < self.floors[0]:
            raise ValueError("PLC floor range ends before it starts")
        return self


class PlcTable(Model):
    towers: tuple[int, ...] = Field(min_length=1)
    rows: tuple[PlcRow, ...]


class Plc(Model):
    source: Ref
    review: str | None = None
    tables: tuple[PlcTable, ...]


class Stage(Model):
    stage: str
    percent: int = Field(ge=0, le=100)


class PaymentPlan(Model):
    name: str
    applies_to: tuple[str, ...] = Field(min_length=1)
    source: Ref
    stages: tuple[Stage, ...] = Field(min_length=1)


class Restricted(Model):
    id: str
    topic: str
    source: Ref
    redirect: str | None = None


class Conflict(Model):
    field: str
    candidates: dict[str, str]
    status: Literal["needs_review", "resolved"] = "needs_review"


class ProjectMeta(Model):
    id: str
    tenant: str
    name: str
    phase: str | None = None
    version: int = Field(ge=1)
    status: Literal["draft", "in_review", "published", "superseded", "revoked"]
    approved_by: str | None = None
    approved_at: datetime | None = None


class Pitch(Model):
    """How the call opens and which facts the agent leads with once the caller is interested."""

    name: str  # spoken project name, for example "Grandstand"
    location: str  # spoken location phrase, for example "गुरुग्राम के Sector 99A"
    highlights: tuple[str, ...] = Field(min_length=3, max_length=4)  # fact ids, in pitch order


class Project(Model):
    schema_id: Literal["project-facts/v1"] = Field(alias="schema")
    project: ProjectMeta
    pitch: Pitch
    sources: tuple[Source, ...] = Field(min_length=1)
    facts: tuple[Fact, ...] = ()
    units: tuple[Unit, ...] = ()
    pricing: Pricing | None = None
    offers: tuple[Offer, ...] = ()
    charges: tuple[Charge, ...] = ()
    plc: Plc | None = None
    payment_plans: tuple[PaymentPlan, ...] = ()
    # Rental or assured-return schemes need legal-approved wording, which is not modelled yet.
    investment_claims: tuple[()] = ()
    restricted: tuple[Restricted, ...] = ()
    unknown: tuple[str, ...] = ()
    conflicts: tuple[Conflict, ...] = ()


class TenantMeta(Model):
    id: str
    name: str


class Greetings(Model):
    morning: str  # before noon
    afternoon: str  # noon to 5 pm
    evening: str


# Questions every call must be able to answer in the operator's own wording, refusals
# included. A call type adds its own lines on top; these are shared by all of them.
REQUIRED_ANSWERS = frozenset(
    {
        "price",
        "size",
        "location",
        "airport",
        "amenities",
        "rera",
        "payment-plan",
        "possession",
        "returns",
        "discount",
        "availability",
        "loan-tax-nri",
        "booking-payment",
        "unknown",
        "lead-source-unknown",
    }
)
TEMPLATE_FIELDS = ("greeting", "agent", "company", "project", "location")


def sentence_count(line: str) -> int:
    return len(re.split(r"(?<=[.!?।])\s+", line.strip()))


def last_sentence(line: str) -> str:
    return re.split(r"(?<=[.!?।])\s+", line.strip())[-1]


class EndLine(Model):
    """A line spoken verbatim to finish a call. Only its last sentence is matched when it is
    spoken, so a line may open with a sentence the model writes itself (the day and time it
    just heard) as long as the last sentence is fixed. `outcome` is recorded for the call and
    `action` is the side effect the line claims, if any."""

    text: str
    outcome: str
    action: str | None = None


class SilenceLines(Model):
    """What the agent says when the caller goes quiet, shared by every call type. `nudge`
    is spoken after the first silence, `goodbye` after the second, which ends the call as
    NO_RESPONSE. Both are spoken verbatim from the phrase cache, never by the reply model."""

    nudge: str
    goodbye: str

    @model_validator(mode="after")
    def lines_fit_the_speech_gate(self):
        long = [name for name in ("nudge", "goodbye") if sentence_count(getattr(self, name)) > 2]
        if long:
            raise ValueError(f"silence lines longer than two sentences: {long}")
        return self


class CallType(Model):
    """One kind of call: its opening, the lines spoken verbatim inside it, the lines that end
    it, and the flow the reply model follows. Adding a call type is a tenant file change, not
    a code change. `flow` and `rules` are instructions given to the model in order; a
    "{name}" in either is replaced by the `lines` or `ends` entry of that name, rendered, so
    the prompt quotes the words the model must actually say. `opening` and every line may use
    {greeting}, {agent}, {company}, {project} and {location}."""

    label: str
    purpose: str
    opening: str
    lines: dict[str, str] = Field(default_factory=dict)
    ends: dict[str, EndLine]
    flow: tuple[str, ...]
    rules: tuple[str, ...] = ()

    @property
    def spoken(self) -> dict[str, str]:
        """Every verbatim line of this call by name, the ending lines included."""
        return {**self.lines, **{name: end.text for name, end in self.ends.items()}}

    @model_validator(mode="after")
    def lines_fit_the_speech_gate(self):
        """Two sentences at most. The speech gate stops a reply at two, so a longer line is
        cut: what it drops is the caveat at the end, and a cut ending line never matches, so
        the call would never hang up."""
        long = sorted(name for name, line in self.spoken.items() if sentence_count(line) > 2)
        if long:
            raise ValueError(f"{self.label}: lines longer than two sentences: {long}")
        return self

    @model_validator(mode="after")
    def ending_lines_are_told_apart(self):
        """Endings are recognised by their last sentence, so two that share one would record
        the wrong outcome, or fire the wrong action."""
        seen: dict[str, str] = {}
        for name, end in self.ends.items():
            clash = seen.setdefault(last_sentence(end.text), name)
            if clash != name:
                raise ValueError(
                    f"{self.label}: ends '{clash}' and '{name}' have the same last sentence"
                )
        return self

    @model_validator(mode="after")
    def instructions_name_real_lines(self):
        known = set(self.spoken)
        for text in (*self.flow, *self.rules):
            for name in re.findall(r"\{(\w+)\}", text):
                if name not in known:
                    raise ValueError(f"{self.label}: instruction names no such line: {name}")
        return self

    @model_validator(mode="after")
    def template_fields_known(self):
        fields = dict.fromkeys(TEMPLATE_FIELDS, "")
        for name, line in {"opening": self.opening, **self.lines}.items():
            try:
                line.format(**fields)
            except (KeyError, IndexError, ValueError) as exc:
                raise ValueError(f"{self.label}: {name} has an unknown placeholder: {exc}") from exc
        return self


class CallScript(Model):
    """The tenant's calls and the voice that speaks them (docs/specs/call-script.md).
    `answers` are the verbatim replies shared by every call type, each keeping its own caveat
    or refusal; `calls` holds one entry per kind of call, and the first is the default.
    `style` is the agent's speaking persona, given to the reply model as written.
    `agent_gender` sets the agent's first-person verb forms (बोल रही हूं / बोल रहा हूं), which
    must also match the voice and the fixed lines."""

    agent_name: str
    agent_gender: Literal["female", "male"]
    style: str
    timezone: str
    greetings: Greetings
    answers: dict[str, str]
    calls: dict[str, CallType]
    # Without it the worker's generic lines are used.
    silence: SilenceLines | None = None

    @property
    def default_call(self) -> str:
        return next(iter(self.calls))

    def call(self, name: str | None) -> CallType:
        """The named call type, or the default when the name is empty or unknown."""
        return self.calls.get(name or "") or self.calls[self.default_call]

    @model_validator(mode="after")
    def answers_fit_the_speech_gate(self):
        long = sorted(key for key, line in self.answers.items() if sentence_count(line) > 2)
        if long:
            raise ValueError(f"answers longer than two sentences: {long}")
        return self

    @model_validator(mode="after")
    def every_expected_answer_exists(self):
        missing = REQUIRED_ANSWERS - set(self.answers)
        if missing:
            raise ValueError(f"missing answers: {sorted(missing)}")
        return self

    @model_validator(mode="after")
    def at_least_one_call_exists(self):
        if not self.calls:
            raise ValueError("call_script.calls is empty: a tenant needs at least one call type")
        return self


class TenantPolicy(Model):
    schema_id: Literal["tenant-policy/v1"] = Field(alias="schema")
    tenant: TenantMeta
    version: int = Field(ge=1)
    approver_role: Literal["project_manager"]
    max_price_age_days: int = Field(ge=1, le=365)
    call_script: CallScript
    caveats: dict[str, str]
    banned_claims: tuple[str, ...]
    handoff_triggers: tuple[str, ...]
    pronunciations: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def core_caveats_exist(self):
        missing = {"price-exclusions", "stale-price"} - set(self.caveats)
        if missing:
            raise ValueError(f"missing caveats: {sorted(missing)}")
        return self
