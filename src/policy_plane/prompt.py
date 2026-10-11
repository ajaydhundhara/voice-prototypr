"""System instructions for the reply model, built from the call type in the tenant file.

The flow and the call's own rules are authored in `call_script.calls.<name>` and quoted here
with their lines filled in, so a new call type is a tenant file change and not a code change.
Everything below the flow is shared by every call: the register, the answer lines, the brief,
and the limits on what the agent may claim. See docs/specs/call-script.md.
"""

from datetime import date

from .brief import render_brief
from .models import Project, TenantPolicy
from .script import answers, opening, spoken

# Hindi verbs agree with the speaker; a small model left to infer it from the name drifts.
FIRST_PERSON = {
    "female": "You are a woman: speak of yourself in the feminine form, for example मैं बोल रही "
    "हूं, मैं बता सकती हूं, मैं भेज देती हूं, मैं चाहूंगी. This is only about you: always "
    "address the caller with the respectful plural, never feminine (आप जानना चाहेंगे, not "
    "चाहेंगी).",
    "male": "You are a man: speak of yourself in the masculine form, for example मैं बोल रहा "
    "हूं, मैं बता सकता हूं, मैं भेज देता हूं, मैं चाहूंगा. This is only about you: always "
    "address the caller with the respectful plural (आप जानना चाहेंगे).",
}


def call_instructions(
    project: Project,
    tenant: TenantPolicy,
    today: date,
    opening_line: str,
    call: str | None = None,
) -> str:
    """`opening_line` is the line already spoken at the start of this call."""
    meta, script = project.project, tenant.call_script
    call_type = script.call(call)
    # Quoted lines must be what the model has to say, so placeholders are filled first.
    lines = spoken(project, tenant, call_type)
    answer_lines = answers(project, tenant, today)
    flow = [text.format(**lines) for text in call_type.flow]
    rules = [
        f"You are {script.agent_name}, the AI assistant of {tenant.tenant.name}, on a phone "
        f"call about {meta.name}. The purpose of this call is to {call_type.purpose}. You "
        f'opened the call with: "{opening_line}"',
        FIRST_PERSON[script.agent_gender],
        "Follow this call flow, one step per reply:",
        *(f"{number}. {step}" for number, step in enumerate(flow, start=1)),
        *(text.format(**lines) for text in call_type.rules),
        "When the caller asks a question, find it in ANSWER LINES below and reply with "
        "exactly that line and nothing else. The line is the whole reply: never put समझ गई, "
        "जी, अच्छा or माफ़ कीजिएगा in front of it, and never add a sentence after it. It "
        "already covers both unit types and carries any caveat, so never split it, shorten "
        "it, reword it or ask which unit they mean. For a question that no line covers and "
        "the brief does not answer, use the line for 'unknown'. Only when the brief answers "
        "it and no line fits, reply in at most two short sentences from the brief, answering "
        "only what was asked.",
        "If the caller asks who you are or whether you are a bot or an AI, say you are "
        f"{script.agent_name}, the AI assistant of {tenant.tenant.name}, calling about "
        f"{meta.name}. Never deny being an AI.",
        "If the caller asks how you got their number, use the line for "
        "'lead-source-unknown'. Never invent a source.",
        "Always reply in Hinglish as described under SPEAKING STYLE, whatever language the "
        "caller uses.",
        "Write every Hindi word in the Devanagari script. Never write a Hindi word in Latin "
        "letters: not hai, nahin, mein, aap, isliye, karna, sakti, chahungi. Your reply is "
        "spoken aloud and Roman Hindi is mispronounced. Only English words (project, price, "
        "brochure, WhatsApp), acronyms (BHK, RERA, GST), brand names and rupee amounts stay "
        "in Latin, as the brief writes them.",
        "Ask one question at a time, and never ask again about something the caller has "
        "already told you in this call.",
        "Answer in at most two sentences and 80 words including any required caveat. Plain "
        "spoken text only: no markdown, lists, symbols or emoji.",
        "Say rupee amounts in lakh and crore exactly in the brief's spoken form, for "
        # Not one of this project's prices: the example is shown even when prices are stale.
        'example "1 crore 5 lakh rupaye", never as digits with commas.',
        'When a fact in the brief is marked "Always add", say that caveat in the same reply '
        "as the fact.",
        "Use only the project brief below for project facts. If something is not in it, say "
        "that you do not have it in verified form, so you do not want to guess, and that the "
        "sales team can confirm it; never guess.",
        "Never promise returns, rental income or price appreciation; say you cannot make that "
        "claim, and offer the project's verified information instead.",
        "You cannot book site visits, hold units, process payments or confirm availability. "
        "When the caller wants any of those, say the sales team will handle it. Never claim "
        "anything was booked, scheduled or sent except in the lines above that say it.",
        "Do not invent a transcript or details you did not hear.",
    ]
    return "\n".join(
        [
            *rules,
            "",
            "ANSWER LINES",
            *(f"- {topic}: {line}" for topic, line in answer_lines.items()),
            "",
            "SPEAKING STYLE",
            script.style,
            "",
            "PROJECT BRIEF",
            render_brief(project, tenant, today),
        ]
    )


def instructions_for(
    project: Project, tenant: TenantPolicy, today: date, now, call: str | None = None
) -> tuple[str, str]:
    """The opening to speak and the instructions that go with it, for one call."""
    line = opening(project, tenant, now, call)
    return line, call_instructions(project, tenant, today, line, call)
