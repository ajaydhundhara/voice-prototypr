import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from livekit.agents.worker import ServerEnvOption

from voice_plane import worker
from voice_plane.engine import split_sentences

TENANT_DIR = Path(__file__).resolve().parents[1] / "projects/ats-homekraft"

LIVE = {
    "voice_mode": "live",
    "livekit_url": "wss://example.livekit.cloud",
    "livekit_api_key": "key",
    "livekit_api_secret": "secret",
    "gemma_url": "http://127.0.0.1:8081/v1/chat/completions",
    "gemma_health_url": "http://127.0.0.1:8081/health",
    "gemma_model": "gemma",
    "llm_url": "https://llm.example/v1/chat/completions",
    "llm_health_url": "https://llm.example/v1/models",
    "llm_api_key": "key",
    "llm_model": "model",
    "qwen_url": "http://127.0.0.1:8881/v1/audio/speech/stream",
    "qwen_health_url": "http://127.0.0.1:8881/health",
    "qwen_model": "qwen",
    "qwen_voice": "voice",
}


@pytest.fixture
def prerendered(monkeypatch):
    """Record fixed lines main() pre-renders, without contacting a TTS server."""
    lines = []

    async def prerender(texts):
        lines.extend(texts)

    monkeypatch.setattr(worker, "prerender", prerender)
    return lines


def test_worker_builds_for_production_start_beside_local_asr(monkeypatch, settings, prerendered):
    started = []
    monkeypatch.setattr(worker, "s", settings.model_copy(update=LIVE))
    monkeypatch.setattr(worker.silero.VAD, "load", lambda **_: None)
    monkeypatch.setattr(worker.cli, "run_app", started.append)
    monkeypatch.setenv("LIVEKIT_AGENT_NAME", "")  # main() sets it; restored afterwards
    worker.main()  # raised ValueError when the log level was "WARNING"
    (server,) = started
    # The opening is pre-rendered sentence by sentence, as spoken, before any call.
    assert prerendered[:2] == worker.split_sentences(worker.DISCLOSURE)
    # `start` is production mode, whose default health-server port 8081 is Gemma's.
    assert ServerEnvOption.getvalue(server._port, devmode=False) == 0


IST = ZoneInfo("Asia/Kolkata")


def test_call_without_project_uses_generic_demo(monkeypatch, settings):
    monkeypatch.setattr(worker, "s", settings)
    setup = worker.call_setup(datetime(2026, 9, 29, 10, tzinfo=IST))
    assert (setup.instructions, setup.opening) == (worker.PROMPT, worker.DISCLOSURE)
    assert setup.ends == () and setup.steps == ()
    assert setup.silence == (worker.NUDGE, worker.GOODBYE)


def test_call_with_project_opens_with_the_tenant_script(monkeypatch, settings):
    grandstand = str(TENANT_DIR / "grandstand")
    monkeypatch.setattr(worker, "s", settings.model_copy(update={"project_dir": grandstand}))
    setup = worker.call_setup(datetime(2026, 9, 29, 18, tzinfo=IST))
    assert "ATS HomeKraft Grandstand" in setup.instructions
    assert "3 crore 18 lakh 75 hazaar rupaye" in setup.instructions
    assert setup.opening.startswith(
        "नमस्ते जी, गुड ईवनिंग, मैं प्रिया, ATS HomeKraft की AI assistant बोल रही हूं।"
    )
    assert setup.opening.endswith("क्या अभी एक मिनट बात हो सकती है?")
    assert setup.opening in setup.instructions and "AI वॉइस" not in setup.opening
    # The overview names the project and location; the opening leaves them for it.
    assert setup.steps[0].startswith("शुक्रिया। Grandstand गुरुग्राम के Sector 99A")
    assert "WhatsApp" in setup.steps[1]
    # Every scripted answer is pre-rendered too, so a refusal plays without synthesis.
    assert any("Possession की confirmed date" in line for line in setup.steps)
    assert [(e.outcome, e.action) for e in setup.ends] == [
        ("BROCHURE_SENT", "send_brochure"),
        ("NOT_INTERESTED", None),
        ("DO_NOT_CONTACT", "mark_do_not_contact"),
        ("HUMAN_REQUESTED", "human_callback_requested"),
    ]
    # All three greetings' openings are pre-rendered, whatever the time of this call, and so
    # is every line the reply model speaks verbatim.
    fixed = setup.fixed_lines()
    assert all(any(g in line for line in fixed) for g in ("मॉर्निंग", "आफ्टरनून", "ईवनिंग"))
    assert all(
        any(sentence in line for line in fixed)
        for sentence in ("शुक्रिया।", "कोई बात नहीं जी।", "आप आराम से देख लीजिएगा, धन्यवाद जी।")
    )
    # The silence lines come from the tenant file and are pre-rendered with the rest.
    assert setup.silence[0] == "क्या मेरी आवाज़ आ रही है?"
    assert all(
        any(sentence in line for line in fixed) for sentence in split_sentences(setup.silence[1])
    )
    # Tenant pronunciations apply to what is synthesized, not to the reply text.
    assert setup.pronounce("Grandstand Sector 99A mein") == "Grandstand सेक्टर निन्यानवे A mein"
    stale = worker.call_setup(datetime(2026, 10, 16, 10, tzinfo=IST))
    assert "Do not quote any price" in stale.instructions
    assert "3 crore 18 lakh" not in stale.instructions
    # The scripted price line states prices, so it is withdrawn with the brief's.
    assert "3 करोड़ 18 लाख 75 हज़ार रुपये" not in stale.instructions
    assert any("करंट प्राइसिंग" in line for line in stale.steps)


def test_the_selected_call_type_decides_the_opening_and_the_endings(monkeypatch, settings):
    grandstand = str(TENANT_DIR / "grandstand")
    monkeypatch.setattr(worker, "s", settings.model_copy(update={"project_dir": grandstand}))
    assert worker.call_types() == ["intro", "follow-up"]
    assert worker.dispatched("a" * 32) == ("a" * 32, "")
    assert worker.dispatched("a" * 32 + ":follow-up") == ("a" * 32, "follow-up")
    setup = worker.call_setup(datetime(2026, 9, 29, 18, tzinfo=IST), "follow-up")
    assert "brochure आपके WhatsApp पर share किया था" in setup.opening
    assert [e.outcome for e in setup.ends][:3] == [
        "SITE_VISIT_REQUESTED",
        "CALLBACK_SCHEDULED",
        "BROCHURE_RESENT",
    ]
    # The site-visit ending is a single fixed sentence, so the model can name the day and
    # time in the sentence before it and still finish on the line that ends the call.
    site_visit = next(e for e in setup.ends if e.outcome == "SITE_VISIT_REQUESTED")
    assert site_visit.line == "Sales team आपसे contact करके exact timing confirm कर देगी।"
    assert any("Weekend convenient रहेगा या weekday?" in line for line in setup.steps)
    # An unknown selection falls back to the default call rather than failing the call.
    fallback = worker.call_setup(datetime(2026, 9, 29, 18, tzinfo=IST), "no-such-call")
    assert fallback.opening == worker.call_setup(datetime(2026, 9, 29, 18, tzinfo=IST)).opening


def test_worker_refuses_to_start_when_project_fails_checks(
    monkeypatch, settings, tmp_path, prerendered
):
    shutil.copytree(TENANT_DIR, tmp_path / "ats-homekraft")
    project = tmp_path / "ats-homekraft/grandstand/project.yaml"
    project.write_text(project.read_text().replace("net_price: 31875000", "net_price: 31000000"))
    live = {**LIVE, "project_dir": str(project.parent)}
    monkeypatch.setattr(worker, "s", settings.model_copy(update=live))
    with pytest.raises(SystemExit, match="net price is not base price - discount"):
        worker.main()
