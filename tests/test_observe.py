import asyncio
import json
import os
import shutil
import stat
import sys
import time

import pytest

from voice_plane.calls import load, main, parse, render
from voice_plane.observe import CallRecord, Machine, local_servers, prune


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_report_names_the_outcome_and_the_action_a_call_owes():
    """The worker's end record has the reason; only the engine's event has the outcome."""
    records = [
        {"kind": "call_started", "t": 1.0, "session": "abc"},
        {"kind": "event", "turn": 1, "type": "action_requested", "action": "send_brochure"},
        {
            "kind": "event",
            "turn": 1,
            "type": "call_ended",
            "reason": "script_complete",
            "outcome": "BROCHURE_SENT",
        },
        {"kind": "call_ended", "t": 9.0, "duration_s": 8.0, "reason": "script_complete"},
    ]
    call = parse("call.jsonl", records)
    assert call.outcome == "BROCHURE_SENT"
    report = render(call)
    assert "ended: script_complete (BROCHURE_SENT)" in report
    assert "action owed: send_brochure" in report


async def test_record_is_owner_only_and_attributes_usage_to_the_current_turn(tmp_path):
    record = CallRecord.open(tmp_path / "calls", "0123456789abcdef")
    record.write("call_started", session="s")
    record.usage({"purpose": "warm", "prompt_tokens": 2800})
    record.event({"session": "s", "turn": 1, "type": "turn_started", "sequence": 4})
    record.usage({"purpose": "asr", "audio_ms": 2600.0, "prompt_tokens": 115})
    record.usage({"purpose": "reply", "prompt_tokens": 2950, "cached_tokens": 2880})
    await record.close(reason="room_disconnected")

    assert record.path.name.endswith("-01234567.jsonl")
    assert stat.S_IMODE(record.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(record.path.parent.stat().st_mode) == 0o700
    kinds = [(r["kind"], r.get("turn")) for r in lines(record.path)]
    assert kinds == [
        ("call_started", None),
        ("llm", 0),
        ("event", 1),
        ("asr", 1),
        ("llm", 1),
        ("call_ended", None),
    ]
    rows = lines(record.path)
    assert "session" not in rows[2] and rows[2]["type"] == "turn_started"
    assert rows[-1]["reason"] == "room_disconnected"


async def test_record_write_after_close_is_ignored(tmp_path):
    record = CallRecord.open(tmp_path, "abcdef0123456789")
    await record.close(reason="worker_exit")
    record.write("event", type="late")
    assert [r["kind"] for r in lines(record.path)] == ["call_ended"]


def test_prune_removes_only_records_past_retention(tmp_path):
    old, new, other = tmp_path / "old.jsonl", tmp_path / "new.jsonl", tmp_path / "notes.txt"
    for path in (old, new, other):
        path.write_text("{}")
    now = time.time()
    os.utime(old, (now - 8 * 86400, now - 8 * 86400))
    os.utime(other, (now - 8 * 86400, now - 8 * 86400))
    assert prune(tmp_path, 7, now) == 1
    assert not old.exists() and new.exists() and other.exists()


async def test_machine_samples_system_and_reports_exited_processes():
    child = await asyncio.create_subprocess_exec(
        sys.executable, "-c", "import time; time.sleep(30)"
    )
    machine = Machine({"worker": os.getpid(), "tts": child.pid, "missing": 2**22 + 12345})
    first = machine.sample()
    assert {"cpu_pct", "mem_available_mb", "swap_used_mb", "swap_in_mb"} <= first.keys()
    assert set(first["procs"]) == {"worker", "tts"}
    assert first["procs"]["worker"]["rss_mb"] > 0
    if sys.platform == "darwin":
        assert first["procs"]["worker"]["footprint_mb"] > 0
        assert first["pressure"] in {"normal", "warn", "critical"}
    child.kill()
    await child.wait()
    assert machine.sample()["procs"]["tts"] == {"gone": True}
    assert "tts" not in machine.sample()["procs"]


@pytest.mark.skipif(not shutil.which("lsof"), reason="lsof finds listening processes")
async def test_local_servers_joins_roles_on_one_port_and_skips_hosted_urls():
    server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        found = await local_servers(
            {
                "asr": f"http://127.0.0.1:{port}/v1/chat/completions",
                "llm": f"http://127.0.0.1:{port}/v1/chat/completions",
                "tts": "https://api.example.com/v1/audio",
            }
        )
    finally:
        server.close()
        await server.wait_closed()
    assert found == {"asr+llm": os.getpid()}


def call_records():
    def event(turn, kind, **data):
        return {"kind": "event", "t": 1, "turn": turn, "type": kind, **data}

    def metric(turn, name, value):
        return event(turn, "metric", name=name, value=value)

    return [
        {
            "kind": "call_started",
            "t": 1_791_000_000,
            "project_dir": "projects/ats-homekraft/grandstand",
            "system_prompt_chars": 10486,
            "system_prompt_sha256": "abc123def456",
            "models": {"asr": "gemma", "llm": "gemma", "tts": "qwen"},
            "voice": "priya",
            "llm_host": "127.0.0.1:8081",
            "context_limit": 100_000,
            "cache": {"enabled": True, "exact_hits": 10, "exact_stores": 20},
        },
        {"kind": "llm", "turn": 0, "purpose": "warm", "prompt_tokens": 2800, "prompt_ms": 5700},
        event(0, "segment", text="नमस्ते जी।"),
        metric(0, "endpointing_ms", 608),
        event(1, "turn_started"),
        {"kind": "asr", "turn": 1, "purpose": "asr", "audio_ms": 2600.0},
        metric(1, "asr_ms", 821),
        event(1, "transcript", role="user", text="हां जी बताइए"),
        metric(1, "first_segment_ms", 511),
        metric(1, "first_tts_chunk_ms", 160),
        metric(1, "speech_end_to_first_audio_ms", 2525),
        metric(1, "first_tts_chunk_ms", 450),
        {
            "kind": "llm",
            "turn": 1,
            "purpose": "reply",
            "messages": 2,
            "prompt_tokens": 2950,
            "cached_tokens": 2880,
            "completion_tokens": 50,
            "tokens_per_s": 22.0,
        },
        event(1, "interrupted", reason="caller_speech", prior_state="speaking"),
        event(1, "interrupted", reason="new_turn", prior_state="idle"),
        event(1, "interrupted", reason="caller_speech", prior_state="idle"),
        event(1, "transcript", role="assistant", text="जी बिल्कुल।", complete=False),
        metric(1, "backchannel_ms", 300),
        event(1, "error", code="recognition_failed"),
        {
            "kind": "machine",
            "cpu_pct": 30.0,
            "mem_available_mb": 6144,
            "swap_used_mb": 5120,
            "swap_in_mb": 0,
            "pressure": "normal",
            "procs": {"asr+llm": {"cpu_pct": 90.0, "rss_mb": 600, "footprint_mb": 6144}},
        },
        {
            "kind": "machine",
            "cpu_pct": 50.0,
            "mem_available_mb": 5120,
            "swap_used_mb": 5200,
            "swap_in_mb": 12,
            "pressure": "warn",
            "procs": {"asr+llm": {"gone": True}},
        },
        {"kind": "server_end", "cache": {"enabled": True, "exact_hits": 13, "exact_stores": 26}},
        {"kind": "call_ended", "duration_s": 85.4, "reason": "room_disconnected"},
    ]


def test_report_shows_transcript_timings_tokens_context_and_machine_load():
    text = render(parse("20261004-111530-1dec013c.jsonl", call_records()))
    assert "1m 25s · 1 caller turns · ended: room_disconnected" in text
    assert "Turn 0 · opening\n  AI: नमस्ते जी।" in text
    assert "Caller (2.6 s audio): हां जी बताइए" in text
    assert "AI [INCOMPLETE]: जी बिल्कुल।" in text
    # The endpointing metric arrives tagged with the previous turn.
    assert "endpoint 608 · asr 821 · llm→1st sentence 511 · tts 1st chunk 160" in text
    assert "longest wait for a later sentence 450" in text
    assert "prompt 2,950 tok (2,880 cached, 98%) · reply 50 tok · 22.0 tok/s" in text
    assert "context 3.0% of 100,000 · 2 messages" in text
    assert "caller_speech while speaking; error recognition_failed; 1 backchannel(s)" in text
    assert "new_turn" not in text
    assert (
        "Interruptions 1 · backchannels 1 · caller silences 0 · "
        "errors 1: recognition_failed (turn 1)"
    ) in text
    assert "prompt cache this call: 3 hits, 6 stores" in text
    assert "swapped in during call 12 MB · pressure worst warn" in text
    assert "asr+llm  process exited during the call" in text
    assert "footprint peak 6.0 GB" in text


def test_cli_lists_reports_and_deletes_records(tmp_path, capsys):
    path = tmp_path / "20261004-111530-1dec013c.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in call_records()) + "\n{")
    assert len(load(path)) == len(call_records())  # partial last line is skipped
    main(["--dir", str(tmp_path)])
    assert "1dec013c" in capsys.readouterr().out
    main(["--dir", str(tmp_path), "report", "1dec013c"])
    assert "हां जी बताइए" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["--dir", str(tmp_path), "delete"])
    main(["--dir", str(tmp_path), "delete", "1dec013c"])
    assert not path.exists()


def test_report_attaches_late_prompt_counts_to_replies_cut_by_the_speech_gate():
    records = [
        {"kind": "call_started", "context_limit": 100_000},
        {"kind": "event", "turn": 1, "type": "transcript", "role": "user", "text": "बताइए"},
        {
            "kind": "llm",
            "turn": 1,
            "purpose": "reply",
            "request": 1,
            "messages": 2,
            "stream": "closed_early",
            "streamed_chars": 240,
        },
        {"kind": "event", "turn": 2, "type": "turn_started"},
        {"kind": "llm", "turn": 2, "purpose": "prompt_count", "request": 1, "prompt_tokens": 2900},
    ]
    text = render(parse("x.jsonl", records))
    assert "prompt 2,900 tok · reply cut: speech gate stopped at 2 sentences/80 words" in text
    assert "(240 chars read)" in text
    assert "context 2.9% of 100,000" in text
