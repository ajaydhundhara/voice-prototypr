"""Review local call records (see `observe.py`).

    python -m voice_plane.calls                  list recorded calls
    python -m voice_plane.calls report [NAME]    turn-by-turn report (latest call by default)
    python -m voice_plane.calls delete NAME      delete one record (or --all)

NAME is a record file name or any unique part of it, such as the session prefix.
"""

import argparse
import json
import statistics
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import Settings

# Interruption reasons the engine raises itself while moving on; the rest are worth reviewing.
INTERNAL_INTERRUPTS = {"new_turn", "announcement", "end"}


@dataclass
class Turn:
    number: int
    caller: list[str] = field(default_factory=list)
    agent: str | None = None
    complete: bool | None = None
    segments: list[str] = field(default_factory=list)
    metrics: dict[str, list[float]] = field(default_factory=dict)
    interruptions: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    llm: list[dict] = field(default_factory=list)
    asr: list[dict] = field(default_factory=list)
    backchannels: int = 0
    # Silences waited out after the agent spoke, each answered with the nudge or goodbye.
    silences: list[float] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)


@dataclass
class Call:
    name: str
    started: dict = field(default_factory=dict)
    ended: dict = field(default_factory=dict)
    server_end: dict = field(default_factory=dict)
    turns: dict[int, Turn] = field(default_factory=dict)
    warm: list[dict] = field(default_factory=list)
    machine: list[dict] = field(default_factory=list)
    # The worker's end record carries the reason; the engine's event carries the outcome.
    outcome: str = ""

    def turn(self, number: int) -> Turn:
        return self.turns.setdefault(number, Turn(number))

    @property
    def caller_turns(self) -> list[Turn]:
        return [t for n, t in sorted(self.turns.items()) if n > 0 and (t.caller or t.asr)]


def load(path: Path) -> list[dict]:
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            records.append(json.loads(line))
        except ValueError:
            continue  # a call cut off mid-write leaves a partial last line
    return records


def parse(name: str, records: list[dict]) -> Call:
    call = Call(name)
    for r in records:
        kind = r.get("kind")
        if kind == "call_started":
            call.started = r
        elif kind == "call_ended":
            call.ended = r
        elif kind == "server_end":
            call.server_end = r
        elif kind == "machine":
            call.machine.append(r)
        elif kind == "llm":
            if r.get("purpose") == "warm":
                call.warm.append(r)
            elif r.get("purpose") == "prompt_count":
                # Measured after a reply stream closed early; may land in a later turn.
                reply = next(
                    (
                        x
                        for t in call.turns.values()
                        for x in t.llm
                        if x.get("request") == r.get("request")
                    ),
                    None,
                )
                if reply is not None:
                    reply.update(prompt_tokens=r.get("prompt_tokens"))
                    reply.update(cached_tokens=r.get("cached_tokens"))
            else:
                call.turn(r.get("turn", 0)).llm.append(r)
        elif kind == "asr":
            call.turn(r.get("turn", 0)).asr.append(r)
        elif kind == "event":
            _event(call, r)
    return call


def _event(call: Call, e: dict):
    turn = call.turn(e.get("turn", 0))
    kind = e.get("type")
    if kind == "transcript":
        if e.get("role") == "user":
            turn.caller.append(str(e.get("text", "")))
        else:
            turn.agent, turn.complete = str(e.get("text", "")), bool(e.get("complete"))
    elif kind == "segment":
        turn.segments.append(str(e.get("text", "")))
    elif kind == "metric":
        name, value = e.get("name"), e.get("value")
        if not isinstance(value, int | float):
            return
        if name == "endpointing_ms":
            # Emitted just before the utterance starts its turn, so it belongs to the next one.
            call.turn(turn.number + 1).metrics.setdefault(name, []).append(value)
        elif name == "backchannel_ms":
            turn.backchannels += 1
        else:
            turn.metrics.setdefault(name, []).append(value)
    elif (
        kind == "interrupted"
        and e.get("reason") not in INTERNAL_INTERRUPTS
        # While idle there was nothing to interrupt: the caller just started a new utterance.
        and e.get("prior_state") != "idle"
    ):
        turn.interruptions.append(f"{e.get('reason')} while {e.get('prior_state')}")
    elif kind == "call_ended":
        call.outcome = str(e.get("outcome") or "")
    elif kind == "action_requested":
        turn.actions.append(str(e.get("action")))
    elif kind == "silence":
        turn.silences.append(float(e.get("waited_ms") or 0))
    elif kind in ("speech_ignored", "speech_deferred"):
        verb = "ignored" if kind == "speech_ignored" else "held until the opening ended"
        turn.notes.append(f"caller speech {verb} ({e.get('reason')})")
    elif kind == "error":
        turn.errors.append(str(e.get("code")))


def _ms(value: float | None) -> str:
    return "-" if value is None else f"{value:,.0f}"


def _gb(mb: float | None) -> str:
    return "-" if mb is None else f"{mb / 1024:.1f} GB"


def _first(values: list[float] | None) -> float | None:
    return values[0] if values else None


def _duration(seconds: float | None) -> str:
    if seconds is None:
        return "unfinished"
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes}m {rest:02d}s" if minutes else f"{rest}s"


def _context(call: Call, llm: dict) -> str:
    used = (llm.get("prompt_tokens") or 0) + (llm.get("completion_tokens") or 0)
    limit = call.started.get("context_limit")
    return f"{used / limit:.1%} of {limit:,}" if limit and used else "-"


def _llm_line(call: Call, turn: Turn, llm: dict) -> str:
    prompt, cached = llm.get("prompt_tokens"), llm.get("cached_tokens")
    parts = [f"prompt {prompt:,} tok" if prompt is not None else "prompt -"]
    if prompt and cached is not None:
        parts[-1] += f" ({cached:,} cached, {cached / prompt:.0%})"
    if llm.get("completion_tokens") is not None:
        parts.append(f"reply {llm['completion_tokens']:,} tok")
    elif llm.get("stream") == "closed_early":
        # The model was still writing when its stream was closed.
        why = "interrupted" if turn.interruptions else "speech gate stopped at 2 sentences/80 words"
        parts.append(f"reply cut: {why} ({llm.get('streamed_chars', 0):,} chars read)")
    elif llm.get("stream"):
        parts.append(f"reply stream {llm['stream']}")
    if llm.get("tokens_per_s"):
        parts.append(f"{llm['tokens_per_s']:.1f} tok/s")
    if llm.get("prompt_ms") is not None:
        parts.append(f"prefill {_ms(llm['prompt_ms'])} ms")
    parts.append(f"context {_context(call, llm)}")
    if llm.get("messages"):
        parts.append(f"{llm['messages']} messages")
    return " · ".join(parts)


def _latency_line(turn: Turn) -> str:
    m = turn.metrics
    tts = m.get("first_tts_chunk_ms", [])
    parts = [
        f"endpoint {_ms(_first(m.get('endpointing_ms')))}",
        f"asr {_ms(_first(m.get('asr_ms')))}",
        f"llm→1st sentence {_ms(_first(m.get('first_segment_ms')))}",
        f"tts 1st chunk {_ms(_first(tts))}",
        f"speech end→audio {_ms(_first(m.get('speech_end_to_first_audio_ms')))}",
    ]
    if len(tts) > 1:
        parts.append(f"longest wait for a later sentence {_ms(max(tts[1:]))}")
    if stalls := m.get("playback_stall_ms"):
        parts.append(f"PLAYBACK STALLED {_ms(sum(stalls))} ms")
    return "Latency ms: " + " · ".join(parts)


def _summary(call: Call) -> list[str]:
    s, turns = call.started, call.caller_turns
    t0 = s.get("t") or (call.machine[0]["t"] if call.machine else None)
    lines = [f"Call {call.name}"]
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t0)) if t0 else "?"
    lines.append(
        f"Started {when} · {_duration(call.ended.get('duration_s'))} · {len(turns)} caller turns"
        f" · ended: {call.ended.get('reason') or 'unknown'}"
        + (f" ({call.outcome})" if call.outcome else "")
    )
    if s:
        models = s.get("models", {})
        lines.append(
            f"Project {s.get('project_dir') or 'generic demo'} · system prompt "
            f"{s.get('system_prompt_chars', 0):,} chars (sha {s.get('system_prompt_sha256')})"
        )
        lines.append(
            f"Models ASR {models.get('asr')} · LLM {models.get('llm')} ({s.get('llm_host')})"
            f" · TTS {models.get('tts')} voice {s.get('voice')}"
        )
    e2e = [
        (v, t.number)
        for t in turns
        if (v := _first(t.metrics.get("speech_end_to_first_audio_ms"))) is not None
    ]
    if e2e:
        worst = max(e2e)
        lines.append(
            f"Speech end → first audio: median {_ms(statistics.median(v for v, _ in e2e))} ms"
            f" · worst {_ms(worst[0])} ms (turn {worst[1]})"
        )
    replies = [r for t in turns for r in t.llm]
    if replies:
        peak = max(replies, key=lambda r: r.get("prompt_tokens") or 0)
        prompt = sum(r.get("prompt_tokens") or 0 for r in replies)
        cached = sum(r.get("cached_tokens") or 0 for r in replies)
        hit = f" · {cached / prompt:.0%} of prompt tokens served from cache" if prompt else ""
        counted = [r["completion_tokens"] for r in replies if "completion_tokens" in r]
        cut = len(replies) - len(counted)
        lines.append(
            f"LLM: context peak {_context(call, peak)}{hit} · "
            f"{sum(counted):,} reply tokens in {len(counted)} complete replies"
            + (f" · {cut} cut short" if cut else "")
        )
    stalled = [v for t in call.turns.values() for v in t.metrics.get("playback_stall_ms", [])]
    if stalled:
        lines.append(
            f"Playback stalls (audio gaps mid-sentence): {len(stalled)} sentences,"
            f" {_ms(sum(stalled))} ms in total, worst {_ms(max(stalled))} ms"
        )
    interruptions = sum(len(t.interruptions) for t in call.turns.values())
    backchannels = sum(t.backchannels for t in call.turns.values())
    silences = sum(len(t.silences) for t in call.turns.values())
    errors = [f"{e} (turn {t.number})" for t in call.turns.values() for e in t.errors]
    lines.append(
        f"Interruptions {interruptions} · backchannels {backchannels} · "
        f"caller silences {silences} · "
        f"errors {len(errors)}{': ' + ', '.join(errors) if errors else ''}"
    )
    start, end = s.get("cache") or {}, call.server_end.get("cache") or {}
    if start.get("enabled") and end:
        hits = end.get("exact_hits", 0) - start.get("exact_hits", 0)
        stores = end.get("exact_stores", 0) - start.get("exact_stores", 0)
        lines.append(f"LLM server prompt cache this call: {hits} hits, {stores} stores")
    return lines


def _machine(call: Call) -> list[str]:
    samples = call.machine
    if not samples:
        return []
    cpu = [m["cpu_pct"] for m in samples if m.get("cpu_pct") is not None]
    available = [m["mem_available_mb"] for m in samples if "mem_available_mb" in m]
    swap = [m["swap_used_mb"] for m in samples if "swap_used_mb" in m]
    order = {"normal": 0, "warn": 1, "critical": 2}
    pressures = [m["pressure"] for m in samples if m.get("pressure")]
    lines = [
        f"Machine ({len(samples)} samples)",
        f"  system   CPU avg {statistics.mean(cpu):.0f}% peak {max(cpu):.0f}% · available memory"
        f" min {_gb(min(available))} · swap used max {_gb(max(swap))} · swapped in during"
        f" call {sum(m.get('swap_in_mb', 0) for m in samples):,} MB · pressure worst "
        f"{max(pressures, key=lambda p: order.get(p, 3)) if pressures else '-'}",
    ]
    names = sorted({name for m in samples for name in m.get("procs", {})})
    for name in names:
        stats = [m["procs"][name] for m in samples if name in m.get("procs", {})]
        if any(p.get("gone") for p in stats):
            lines.append(f"  {name:<8} process exited during the call")
        live = [p for p in stats if not p.get("gone")]
        if not live:
            continue
        cpus = [p["cpu_pct"] for p in live]
        footprint = [p["footprint_mb"] for p in live if "footprint_mb" in p]
        memory = (
            f"footprint peak {_gb(max(footprint))}"
            if footprint
            else (f"rss peak {_gb(max(p['rss_mb'] for p in live))}")
        )
        lines.append(
            f"  {name:<8} CPU avg {statistics.mean(cpus):.0f}% peak {max(cpus):.0f}% · {memory}"
            f" · page-ins {sum(p.get('pageins', 0) for p in live):,}"
        )
    return lines


def render(call: Call) -> str:
    lines = _summary(call)
    for warm in call.warm:
        lines.append(
            f"LLM warm-up: prompt {warm.get('prompt_tokens', '-')} tok, "
            f"prefill {_ms(warm.get('prompt_ms'))} ms"
        )
    lines.append("")
    for number, turn in sorted(call.turns.items()):
        if number == 0:
            lines.append("Turn 0 · opening")
            if turn.segments:
                lines.append("  AI: " + " ".join(turn.segments))
        else:
            lines.append(f"Turn {number}")
            audio = sum(a.get("audio_ms", 0) for a in turn.asr) / 1000
            for text in turn.caller or ["(no transcript)"]:
                lines.append(f"  Caller ({audio:.1f} s audio): {text}")
            if turn.agent is not None:
                state = "complete" if turn.complete else "INCOMPLETE"
                lines.append(f"  AI [{state}]: {turn.agent}")
            elif not turn.errors:
                lines.append("  AI: (no reply started)")
            lines.append("  " + _latency_line(turn))
            for llm in turn.llm:
                lines.append("  LLM: " + _llm_line(call, turn, llm))
        notes = turn.interruptions + [f"error {e}" for e in turn.errors]
        notes += [f"action owed: {a}" for a in turn.actions]
        if turn.backchannels:
            notes.append(f"{turn.backchannels} backchannel(s) ignored")
        notes += [f"caller silent {_ms(ms)} ms" for ms in turn.silences]
        notes += turn.notes
        if notes:
            lines.append("  Events: " + "; ".join(notes))
        lines.append("")
    lines.extend(_machine(call))
    return "\n".join(lines).rstrip() + "\n"


def _records(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.jsonl")) if directory.is_dir() else []


def _find(directory: Path, name: str | None) -> Path:
    paths = _records(directory)
    if not paths:
        raise SystemExit(f"No call records in {directory}/.")
    if name is None:
        return paths[-1]
    matches = [p for p in paths if p.name == name or name in p.stem]
    if len(matches) != 1:
        found = ", ".join(p.name for p in matches) or "none"
        raise SystemExit(f"'{name}' must match exactly one record (matched: {found}).")
    return matches[0]


def _list(directory: Path) -> str:
    rows = []
    for path in _records(directory):
        call = parse(path.name, load(path))
        e2e = [
            v
            for t in call.caller_turns
            if (v := _first(t.metrics.get("speech_end_to_first_audio_ms"))) is not None
        ]
        errors = sum(len(t.errors) for t in call.turns.values())
        rows.append(
            f"{path.stem:<26} {_duration(call.ended.get('duration_s')):>10}"
            f" {len(call.caller_turns):>5} turns  worst reply {_ms(max(e2e, default=None)):>6} ms"
            f"  errors {errors:<3} ended: {call.ended.get('reason') or 'unknown'}"
            + (f" ({call.outcome})" if call.outcome else "")
        )
    return "\n".join(rows) if rows else f"No call records in {directory}/."


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(
        prog="python -m voice_plane.calls",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--dir", help="records directory (default: CALL_RECORDS_DIR)")
    sub = parser.add_subparsers(dest="command")
    report = sub.add_parser("report", help="turn-by-turn report")
    report.add_argument("name", nargs="?")
    delete = sub.add_parser("delete", help="delete records")
    delete.add_argument("name", nargs="?")
    delete.add_argument("--all", action="store_true")
    args = parser.parse_args(argv)
    folder = args.dir or Settings().call_records_dir
    if not folder:
        raise SystemExit("Set CALL_RECORDS_DIR in .env (for example .calls) or pass --dir.")
    directory = Path(folder)
    if args.command == "report":
        path = _find(directory, args.name)
        sys.stdout.write(render(parse(path.name, load(path))))
    elif args.command == "delete":
        if args.all == bool(args.name):
            raise SystemExit("Give one record name, or --all.")
        paths = _records(directory) if args.all else [_find(directory, args.name)]
        for path in paths:
            path.unlink()
        print(f"Deleted {len(paths)} record(s).")
    else:
        print(_list(directory))


if __name__ == "__main__":
    main()
