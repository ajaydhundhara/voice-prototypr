import copy
import re
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import yaml

from policy_plane.brief import inr, inr_words, render_brief
from policy_plane.loader import (
    PolicyError,
    freshness,
    load_project,
    parse_project,
    parse_tenant,
    plc_per_sqft_paise,
)
from policy_plane.prompt import call_instructions
from policy_plane.script import answers, call_choices, greeting, opening, spoken
from policy_plane.testset import generate

GRANDSTAND = Path(__file__).resolve().parents[1] / "projects/ats-homekraft/grandstand"
TODAY = date(2026, 9, 29)


@pytest.fixture(scope="module")
def grandstand():
    return load_project(GRANDSTAND)


@pytest.fixture
def raw():
    return yaml.safe_load((GRANDSTAND / "project.yaml").read_text(encoding="utf-8"))


def problems(data, tenant):
    with pytest.raises(PolicyError) as exc:
        parse_project(data, tenant)
    return exc.value.problems


def test_grandstand_loads_and_source_checksums_match(grandstand):
    tenant, project = grandstand
    assert project.project.tenant == tenant.tenant.id
    assert {u.type: u.rera_carpet_sqft for u in project.units} == {"3.5 BHK": 1206, "4.5 BHK": 1634}
    assert project.pricing.units[0].net_price_paise == 31_875_000 * 100


def test_price_arithmetic_errors_are_reported(grandstand, raw):
    tenant, _ = grandstand
    raw["pricing"]["units"][0]["base_price"] += 1
    raw["pricing"]["units"][1]["net_price"] -= 1
    found = problems(raw, tenant)
    assert "pricing 3.5 BHK: base price is not rate x total_area_sqft" in found
    assert "pricing 4.5 BHK: net price is not base price - discount" in found


def test_payment_plan_must_sum_to_100(grandstand, raw):
    tenant, _ = grandstand
    raw["payment_plans"][0]["stages"][0]["percent"] = 20
    assert "payment plan 25 x 4: stages sum to 110 percent, not 100" in problems(raw, tenant)


def test_excluded_and_unknown_sources_cannot_be_cited(grandstand, raw):
    tenant, _ = grandstand
    raw["facts"][0]["source"] = "partner-highlights@1"
    raw["facts"][1]["source"] = "missing-doc@1"
    found = problems(raw, tenant)
    assert "fact developer cites excluded source 'partner-highlights'" in found
    assert "fact promoter cites unknown source 'missing-doc'" in found


def test_carpet_area_cannot_exceed_total_area(grandstand, raw):
    tenant, _ = grandstand
    raw["units"][0]["rera_carpet_sqft"] = 3000
    assert "unit 3.5 BHK: carpet area exceeds total area" in problems(raw, tenant)


def test_publishing_requires_project_manager_approval_and_no_open_conflicts(grandstand, raw):
    tenant, _ = grandstand
    raw["project"]["status"] = "published"
    raw["conflicts"] = [{"field": "towers", "candidates": {"brochure": "10", "message": "9"}}]
    found = problems(raw, tenant)
    assert "published version needs project_manager approval" in found
    assert "published version has unresolved conflicts" in found


def test_modified_source_file_fails_checksum(grandstand, raw, tmp_path):
    tenant, _ = grandstand
    (tmp_path / "sources").mkdir()
    for source in raw["sources"]:
        if source.get("file"):
            (tmp_path / source["file"]).write_bytes(b"not the approved document")
    with pytest.raises(PolicyError) as exc:
        parse_project(raw, tenant, tmp_path)
    assert "source opp-doc: file does not match its sha256" in exc.value.problems


def test_facts_with_caveat_need_a_tenant_caveat(grandstand, raw):
    tenant, _ = grandstand
    next(f for f in raw["facts"] if f["id"] == "within-10-min")["caveat"] = "made-up"
    assert "fact within-10-min: caveat 'made-up' is not in tenant policy" in problems(raw, tenant)


def test_prices_stop_being_quoted_after_30_days(grandstand):
    tenant, project = grandstand
    assert freshness(project.pricing, tenant, date(2026, 10, 15)) == "current"
    assert freshness(project.pricing, tenant, date(2026, 10, 16)) == "stale"
    assert freshness(project.pricing, tenant, date(2026, 9, 14)) == "not_yet_effective"
    stale = render_brief(project, tenant, date(2026, 10, 16))
    assert "Rs 3,18,75,000" not in stale
    assert "Do not quote any price" in stale
    assert "Inaugural discount" not in stale


def test_reconfirmation_extends_quoting(grandstand):
    tenant, project = grandstand
    reconfirmed = project.pricing.model_copy(update={"last_confirmed": date(2026, 10, 10)})
    assert freshness(reconfirmed, tenant, date(2026, 11, 9)) == "current"
    assert freshness(reconfirmed, tenant, date(2026, 11, 10)) == "stale"


def test_brief_separates_areas_adds_caveats_and_hides_restricted_content(grandstand):
    tenant, project = grandstand
    brief = render_brief(project, tenant, TODAY)
    assert "total area 2,125 sq ft; RERA carpet area 1,206 sq ft" in brief
    assert 'price Rs 3,18,75,000, spoken "3 crore 18 lakh 75 hazaar rupaye"' in brief
    assert 'per sq ft of total area Rs 15,000, spoken "15 hazaar rupaye"' in brief
    assert "ट्रैवल टाइम अंदाज़न है" in brief
    assert "प्लान्ड इंफ्रास्ट्रक्चर है" in brief
    assert "Licence number 37" not in brief  # handoff facts are topics only, never values
    assert "HDFC" not in brief and "99999055551401" not in brief
    assert "bank account details for payments. Say instead" in brief


def test_other_projects_do_not_leak_into_the_brief(grandstand, raw):
    tenant, _ = grandstand
    other = copy.deepcopy(raw)
    other["project"].update(id="other", name="Other Project")
    brief = render_brief(parse_project(other, tenant), tenant, TODAY)
    assert brief.startswith("PROJECT: Other Project")
    assert "ATS HomeKraft Grandstand" not in brief


def test_plc_calculator_uses_floor_bands_and_refuses_gaps(grandstand):
    _, project = grandstand
    assert plc_per_sqft_paise(project, 10, 15) == 500 * 100
    assert plc_per_sqft_paise(project, 5, 40) == 0
    assert plc_per_sqft_paise(project, 5, 13) is None  # not in the price list
    assert plc_per_sqft_paise(project, 9, 10) is None  # tower without a table


def test_generated_test_set_covers_values_follow_ups_and_refusals(grandstand):
    tenant, project = grandstand
    cases = {case.id: case for case in generate(project, tenant, TODAY)}
    assert cases["price-3.5 BHK"].must_include == ("Rs 3,18,75,000",)
    assert cases["area-carpet-4.5 BHK"].must_include == ("1,634",)
    assert cases["restricted-bank-details"].expect == "refuse"
    assert cases["fact-licence"].expect == "follow_up"
    assert any(c.topic == "possession date" and c.expect == "follow_up" for c in cases.values())
    stale = {case.id: case for case in generate(project, tenant, date(2026, 11, 1))}
    assert stale["price-3.5 BHK"].expect == "follow_up"


def test_spoken_rupee_amounts():
    assert inr_words(31_875_000 * 100) == "3 crore 18 lakh 75 hazaar rupaye"
    assert inr_words(45_000_000 * 100) == "4 crore 50 lakh rupaye"
    assert inr_words(2_125_000 * 100) == "21 lakh 25 hazaar rupaye"
    assert inr_words(50_500 * 100) == "50 hazaar 500 rupaye"


def test_call_instructions_follow_the_script_and_embed_the_brief(grandstand):
    tenant, project = grandstand
    line = opening(project, tenant, datetime(2026, 9, 29, 9, tzinfo=ZoneInfo("Asia/Kolkata")))
    instructions = call_instructions(project, tenant, TODAY, line)
    assert f'You opened the call with: "{line}"' in instructions
    script = tenant.call_script
    # Every line the model must speak verbatim is quoted in the instructions, rendered: a
    # quoted "{project}" would be read out as written.
    assert "{project}" not in instructions and "{location}" not in instructions
    for line in spoken(project, tenant, script.call("intro")).values():
        assert f'"{line}"' in instructions
    assert "at most two short sentences" in instructions
    assert "Never claim anything was booked, scheduled or sent" in instructions
    assert "the AI assistant of ATS HomeKraft" in instructions
    assert "Never deny being an AI" in instructions
    # Call 1 does not qualify the lead and does not ask for a visit.
    assert "Never ask about budget" in instructions
    assert "Never suggest a site visit on this call" in instructions
    # Hinglish in the tenant's persona, never the caller's language wholesale.
    assert "matching the caller's language" not in instructions
    assert f"SPEAKING STYLE\n{script.style}\n" in instructions
    assert 'Ration "जी"' in script.style
    # The overview carries the project facts, so the prompt needs no separate pitch section.
    assert "PITCH HIGHLIGHTS" not in instructions
    assert instructions.endswith(render_brief(project, tenant, TODAY))


def test_opening_greets_by_the_callers_local_time(grandstand):
    tenant, project = grandstand
    script = tenant.call_script
    ist = ZoneInfo("Asia/Kolkata")
    assert greeting(script, datetime(2026, 9, 29, 9, tzinfo=ist)) == script.greetings.morning
    assert greeting(script, datetime(2026, 9, 29, 13, tzinfo=ist)) == script.greetings.afternoon
    assert greeting(script, datetime(2026, 9, 29, 19, tzinfo=ist)) == script.greetings.evening
    # 05:00 UTC is 10:30 in India: the server's zone does not decide the greeting.
    assert greeting(script, datetime(2026, 9, 29, 5, tzinfo=UTC)) == "नमस्ते जी, गुड मॉर्निंग"
    line = opening(project, tenant, datetime(2026, 9, 29, 13, tzinfo=ist))
    assert "मैं प्रिया, ATS HomeKraft की AI assistant बोल रही हूं।" in line
    assert "हमारे Grandstand project के बारे में" in line
    assert line.endswith("क्या अभी एक मिनट बात हो सकती है?")
    # The location belongs to the overview, which has no greeting in it.
    brief = spoken(project, tenant, script.call("intro"))["overview"]
    assert brief.startswith("शुक्रिया। Grandstand गुरुग्राम के Sector 99A, Dwarka Expressway पर")
    assert "3.5 और 4.5 BHK options" in brief and "70% open space" in brief


def test_pitch_highlights_must_be_freely_speakable_facts(grandstand, raw):
    tenant, _ = grandstand
    raw["pitch"]["highlights"] = ["architect", "homes", "licence", "no-such-fact"]
    found = problems(raw, tenant)
    assert "pitch highlight 'licence' is not freely speakable" in found
    assert "pitch highlight 'no-such-fact' is not a fact" in found


def test_agent_speaks_of_herself_in_the_gender_the_script_sets(grandstand):
    tenant, project = grandstand
    assert tenant.call_script.agent_gender == "female"
    line = opening(project, tenant, datetime(2026, 9, 29, 9, tzinfo=ZoneInfo("Asia/Kolkata")))
    instructions = call_instructions(project, tenant, TODAY, line)
    assert "You are a woman: speak of yourself in the feminine form" in instructions
    assert "always address the caller with the respectful plural, never feminine" in instructions
    assert "करवा देती हूं" in tenant.call_script.call("intro").ends["brochure_sent"].text
    data = yaml.safe_load((GRANDSTAND.parent / "tenant.yaml").read_text(encoding="utf-8"))
    data["call_script"]["agent_gender"] = "unspecified"
    with pytest.raises(PolicyError):
        parse_tenant(data)
    del data["call_script"]["agent_gender"]
    with pytest.raises(PolicyError):
        parse_tenant(data)


def test_scripted_answers_are_quoted_in_full_and_carry_their_caveat(grandstand):
    tenant, project = grandstand
    instructions = call_instructions(project, tenant, TODAY, "x")
    lines = answers(project, tenant, TODAY)
    assert f"- price: {lines['price']}" in instructions
    # The price line states both units and carries the exclusions caveat itself, in the
    # script's own wording: a two-sentence reply composed by the model had no room for it.
    assert "3 करोड़ 18 लाख 75 हज़ार रुपये" in lines["price"]
    assert "4 करोड़ 50 लाख रुपये" in lines["price"]
    assert "GST" in lines["price"] and "cost sheet sales team confirm करेगी" in lines["price"]
    for topic in ("possession", "returns", "discount", "availability", "unknown"):
        assert f"- {topic}: {tenant.call_script.answers[topic]}" in instructions
    assert "The line is the whole reply" in instructions


def test_the_scripted_price_line_is_withdrawn_once_pricing_goes_stale(grandstand):
    """A fixed line would keep quoting a price the brief has stopped allowing."""
    tenant, project = grandstand
    stale = date(2026, 10, 16)
    assert answers(project, tenant, stale)["price"] == tenant.caveats["stale-price"]
    instructions = call_instructions(project, tenant, stale, "x")
    assert "Do not quote any price" in instructions
    assert "3 करोड़ 18 लाख 75 हज़ार रुपये" not in instructions


def test_a_missing_answer_line_is_rejected():
    data = yaml.safe_load((GRANDSTAND.parent / "tenant.yaml").read_text(encoding="utf-8"))
    del data["call_script"]["answers"]["possession"]
    with pytest.raises(PolicyError, match="missing answers: \\['possession'\\]"):
        parse_tenant(data)


def test_script_lines_must_fit_the_two_sentence_speech_gate(grandstand):
    """A longer line is cut by the gate, and a cut ending line never ends the call."""
    tenant, _ = grandstand
    for call in tenant.call_script.calls.values():
        for line in call.spoken.values():
            assert len(re.split(r"(?<=[.!?।])\s+", line.strip())) <= 2
    data = yaml.safe_load((GRANDSTAND.parent / "tenant.yaml").read_text(encoding="utf-8"))
    ends = data["call_script"]["calls"]["intro"]["ends"]
    ends["brochure_sent"]["text"] = "पहला वाक्य। दूसरा वाक्य। तीसरा वाक्य।"
    with pytest.raises(PolicyError, match="longer than two sentences"):
        parse_tenant(data)


def test_two_endings_may_not_share_a_last_sentence(grandstand):
    """An ending is recognised by its last sentence, so a clash records the wrong outcome."""
    data = yaml.safe_load((GRANDSTAND.parent / "tenant.yaml").read_text(encoding="utf-8"))
    ends = data["call_script"]["calls"]["intro"]["ends"]
    ends["decline"]["text"] = "कुछ और। " + ends["do_not_contact"]["text"].split("। ")[-1]
    with pytest.raises(PolicyError, match="have the same last sentence"):
        parse_tenant(data)


def test_a_flow_step_may_only_name_a_line_that_exists(grandstand):
    data = yaml.safe_load((GRANDSTAND.parent / "tenant.yaml").read_text(encoding="utf-8"))
    data["call_script"]["calls"]["intro"]["flow"] = ["Say exactly: {no_such_line}"]
    with pytest.raises(PolicyError, match="instruction names no such line: no_such_line"):
        parse_tenant(data)


def test_each_call_type_builds_its_own_flow_and_endings(grandstand):
    """A new call type is a tenant file change: the prompt is built from what it declares."""
    tenant, project = grandstand
    assert [c["id"] for c in call_choices(tenant)] == ["intro", "follow-up"]
    assert tenant.call_script.default_call == "intro"
    # An unknown or empty selection falls back to the default rather than failing a call.
    assert tenant.call_script.call("no-such-call").label == tenant.call_script.call("").label
    follow_up = tenant.call_script.call("follow-up")
    instructions = call_instructions(project, tenant, TODAY, "x", "follow-up")
    assert "offer a site visit the sales team will confirm" in instructions
    for line in spoken(project, tenant, follow_up).values():
        assert line in instructions
    # The site-visit ending is one fixed sentence the model must finish on, so the sentence
    # before it can name the day and time it just heard.
    assert follow_up.ends["site_visit"].outcome == "SITE_VISIT_REQUESTED"
    assert follow_up.ends["site_visit"].action == "site_visit_requested"
    assert "Never say the visit is booked or confirmed" in instructions
    # Call 1's rules do not leak into Call 2, which exists to ask for the visit.
    assert "Never suggest a site visit on this call" not in instructions
    assert "brochure has already been sent" in instructions


def test_opening_rejects_unknown_placeholders():
    data = yaml.safe_load((GRANDSTAND.parent / "tenant.yaml").read_text(encoding="utf-8"))
    call = data["call_script"]["calls"]["intro"]
    call["opening"] = "{greeting}, main {caller_name} se baat kar raha hoon"
    with pytest.raises(PolicyError, match="unknown placeholder"):
        parse_tenant(data)


def test_indian_rupee_grouping():
    assert inr(31_875_000 * 100) == "Rs 3,18,75,000"
    assert inr(500_000 * 100) == "Rs 5,00,000"
    assert inr(999 * 100) == "Rs 999"
    assert inr(1234) == "Rs 12.34"


def test_silence_lines_are_tenant_data_and_fit_the_speech_gate(grandstand):
    tenant, _ = grandstand
    assert tenant.call_script.silence.nudge == "क्या मेरी आवाज़ आ रही है?"
    data = yaml.safe_load((GRANDSTAND.parent / "tenant.yaml").read_text(encoding="utf-8"))
    data["call_script"]["silence"]["goodbye"] = "पहला वाक्य। दूसरा वाक्य। तीसरा वाक्य।"
    with pytest.raises(PolicyError, match="silence lines longer than two sentences"):
        parse_tenant(data)
    del data["call_script"]["silence"]
    assert parse_tenant(data).call_script.silence is None
