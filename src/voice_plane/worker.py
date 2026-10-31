"""LiveKit Agents dispatch lifecycle with explicitly controlled audio/VAD/ASR pipeline."""

import asyncio
import hashlib
import logging
import os
import time
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx
from livekit import rtc
from livekit.agents import AgentServer, AutoSubscribe, JobContext, JobRequest, cli, vad
from livekit.plugins import silero

from policy_plane.loader import PolicyError, load_project
from policy_plane.prompt import instructions_for
from policy_plane.script import all_openings, answers, spoken

from .adapters import PROMPT, Gemma, HostedLLM, Qwen
from .config import Settings
from .contracts import PCM, ScriptEnd
from .control import RING_S
from .endpoint import Endpointer
from .engine import CLARIFY, DISCLOSURE, SHORTER, Engine, split_sentences
from .health import dependencies
from .inputs import InputTracks
from .observe import CallRecord, Machine, local_servers, prune, server_info
from .phone import INBOUND_PREFIX, OUTBOUND_PREFIX
from .phrases import CachedPhrases
from .pronounce import pronounce
from .speech import HarnessValidator

s = Settings()
PHRASE_CACHE = Path(".cache/tts")
# Bump when TTS sampling or the pronunciation rules change, so cached phrases are re-rendered.
PHRASE_VERSION = "greedy-t0-rp1.1/pronounce-v1"


@dataclass(frozen=True)
class CallSetup:
    instructions: str
    opening: str
    pronunciations: dict[str, str] = field(default_factory=dict)
    # Every opening this project can use (one per greeting), pre-rendered before calls.
    openings: tuple[str, ...] = ()
    # Lines the reply model speaks verbatim at a step of the script, pre-rendered too.
    steps: tuple[str, ...] = ()
    # Lines the reply model speaks verbatim to finish the call.
    ends: tuple[ScriptEnd, ...] = ()

    def pronounce(self, text: str) -> str:
        return pronounce(text, self.pronunciations)

    def fixed_lines(self) -> list[str]:
        """Sentences spoken verbatim from the phrase cache on calls, as sent to the TTS."""
        verbatim = [*(self.openings or (self.opening,)), *self.steps, *(e.line for e in self.ends)]
        spoken = [s for line in verbatim for s in split_sentences(line)]
        lines = [*spoken, SHORTER, split_sentences(CLARIFY)[0]]
        return [self.pronounce(line) for line in lines]


def call_setup(now: datetime, call: str | None = None) -> CallSetup:
    """Reply instructions, opening and pronunciations for one call of type `call`, loaded
    fresh so the call pins the project version, price freshness and greeting as of its start
    (`now` is timezone-aware). Without a project, the generic demo is used."""
    if not s.project_dir:
        return CallSetup(PROMPT, DISCLOSURE)
    tenant, project = load_project(Path(s.project_dir))
    call_type = tenant.call_script.call(call)
    line, instructions = instructions_for(project, tenant, now.date(), now, call)
    lines = spoken(project, tenant, call_type)
    return CallSetup(
        instructions,
        line,
        tenant.pronunciations,
        tuple(all_openings(project, tenant, call)),
        (*lines.values(), *answers(project, tenant, now.date()).values()),
        tuple(
            ScriptEnd(lines[name], end.outcome, end.action) for name, end in call_type.ends.items()
        ),
    )


def phrase_cache(tts: Qwen) -> CachedPhrases:
    voice = Path("voices") / f"{s.qwen_voice}.wav"
    recording = hashlib.sha256(voice.read_bytes()).hexdigest() if voice.is_file() else "none"
    identity = f"{s.qwen_model}|{s.qwen_voice}|{recording}|{PHRASE_VERSION}"
    return CachedPhrases(tts, PHRASE_CACHE, identity)


async def prerender(lines: list[str]):
    """Synthesize fixed lines before the first call so every call plays them instantly."""
    async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
        tts = Qwen(s, client)
        phrases = phrase_cache(tts)
        try:
            for line in lines:
                async for _ in phrases.stream(line):
                    pass
        finally:
            await tts.close()


class LivePlayback:
    def __init__(self):
        self.source = rtc.AudioSource(24000, 1, queue_size_ms=200)
        self.resampler = None
        self.rate = None

    async def write(self, chunk: PCM):
        frame = rtc.AudioFrame(chunk.data, chunk.sample_rate, 1, len(chunk.data) // 2)
        if self.rate != chunk.sample_rate:
            if self.rate is not None:
                raise ValueError("tts_sample_rate_changed")
            self.rate = chunk.sample_rate
            if chunk.sample_rate != 24000:
                self.resampler = rtc.AudioResampler(chunk.sample_rate, 24000, num_channels=1)
        frames = self.resampler.push(frame) if self.resampler else [frame]
        for frame in frames:
            await self.source.capture_frame(frame)

    async def drain(self):
        if self.resampler:
            for frame in self.resampler.flush():
                await self.source.capture_frame(frame)
            self.resampler = None
        self.rate = None
        await self.source.wait_for_playout()

    def clear(self):
        self.source.clear_queue()
        self.resampler = self.rate = None

    async def close(self):
        self.clear()
        await self.source.aclose()


def call_types() -> list[str | None]:
    """Every call type this worker can be dispatched for; without a project, just the demo."""
    if not s.project_dir:
        return [None]
    tenant, _ = load_project(Path(s.project_dir))
    return list(tenant.call_script.calls)


def dispatched(metadata: str) -> tuple[str, str]:
    """Session id and selected call type from the dispatch metadata ("<sid>" or "<sid>:<call>")."""
    sid, _, call = metadata.partition(":")
    return sid, call


def channel_of(room: str) -> str:
    """How the caller reached this room: "browser", or "inbound"/"outbound" by phone."""
    if room.startswith(INBOUND_PREFIX):
        return "inbound"
    if room.startswith(OUTBOUND_PREFIX):
        return "outbound"
    return "browser"


def caller_of(channel: str, sid: str) -> str:
    """The caller's participant identity in a browser or outgoing-call room."""
    return ("browser-" if channel == "browser" else OUTBOUND_PREFIX) + sid


async def claim_inbound(ctx: JobContext, client: httpx.AsyncClient, headers: dict):
    """Claim the one session for an incoming phone call. Returns (session id, call type,
    caller identity), or None when the API refuses it (busy, or a caller it does not allow)."""
    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
    try:
        async with asyncio.timeout(15):
            caller = await ctx.wait_for_participant(kind=rtc.ParticipantKind.PARTICIPANT_KIND_SIP)
        response = await client.post(
            f"{s.internal_api_url}/internal/phone/inbound",
            headers=headers,
            json={"room": ctx.room.name, "caller": caller.attributes.get("sip.phoneNumber", "")},
            timeout=3,
        )
    except Exception:
        return None
    if response.status_code != 201:
        return None
    claimed = response.json()
    return claimed["id"], claimed["call"], caller.identity


async def answered(room: rtc.Room, participant, stop: asyncio.Event) -> bool:
    """Wait until a dialled phone is picked up or the call ends; True if it was answered."""

    def active() -> bool:
        return participant.attributes.get("sip.callStatus") == "active"

    changed = asyncio.Event()

    def on_change(_, who):
        if who.identity == participant.identity:
            changed.set()

    room.on("participant_attributes_changed", on_change)
    try:
        while not active() and not stop.is_set():
            changed.clear()
            waits = [asyncio.ensure_future(stop.wait()), asyncio.ensure_future(changed.wait())]
            try:
                await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for wait in waits:
                    wait.cancel()
    finally:
        room.off("participant_attributes_changed", on_change)
    return active() and not stop.is_set()


async def accept(request: JobRequest):
    room = request.job.room.name
    if channel_of(room) == "inbound":
        # LiveKit's inbound trunk already refused callers outside PHONE_ALLOWED_NUMBERS; the
        # entrypoint claims the session and hangs up if the API refuses it.
        await request.accept(identity="worker-" + request.job.id, name="AI voice assistant")
        return
    sid, _ = dispatched(request.job.metadata)
    # Only accept a dispatch tied to the current server-side reservation.
    if len(sid) != 32 or room not in {"voice-" + sid, OUTBOUND_PREFIX + sid}:
        await request.reject()
        return
    try:
        async with httpx.AsyncClient(trust_env=False) as client:
            response = await client.post(
                f"{s.internal_api_url}/internal/sessions/{sid}",
                headers={"Authorization": "Bearer " + s.internal_secret},
                json={"joined": False},
                timeout=3,
            )
            response.raise_for_status()
        await request.accept(identity="worker-" + sid, name="AI voice assistant")
    except Exception:
        await request.reject()


async def entrypoint(ctx: JobContext):
    import json

    channel = channel_of(ctx.job.room.name)
    client = httpx.AsyncClient(timeout=15, trust_env=False)
    headers = {"Authorization": "Bearer " + s.internal_secret}
    if channel == "inbound":
        claimed = await claim_inbound(ctx, client, headers)
        if claimed is None:
            await client.aclose()
            await ctx.delete_room()  # hang up
            await ctx.room.disconnect()
            return
        sid, call_type, caller = claimed
    else:
        sid, call_type = dispatched(ctx.job.metadata)
        caller = caller_of(channel, sid)
    stop = asyncio.Event()
    tts = Qwen(s, client)
    playback = LivePlayback()
    endpoint = Endpointer(s)
    model = silero.VAD.load(sample_rate=16000, max_buffered_speech=1)
    try:
        setup = call_setup(datetime.now().astimezone(), call_type)
    except Exception:  # an edited project file failed its checks; refuse the call
        setup = None
    ended = {"reason": None}

    def end(reason: str):
        """Finish the call, keeping the first reason for the call record."""
        if not stop.is_set():
            ended["reason"] = reason
            stop.set()

    record = None
    if s.call_records_dir:
        with suppress(OSError):
            prune(Path(s.call_records_dir), s.call_records_days)
            record = CallRecord.open(Path(s.call_records_dir), sid)
    if record:
        instructions = setup.instructions if setup else PROMPT
        record.write(
            "call_started",
            session=sid,
            channel=channel,
            project_dir=s.project_dir or None,
            call_type=call_type or None,
            opening=setup.opening if setup else None,
            system_prompt_chars=len(instructions),
            system_prompt_sha256=hashlib.sha256(instructions.encode()).hexdigest()[:12],
            models={"asr": s.gemma_model, "llm": s.llm_model, "tts": s.qwen_model},
            voice=s.qwen_voice,
            llm_host=urlparse(s.llm_url).netloc,
            vad={k: v for k, v in s.model_dump().items() if k.startswith("vad_")},
            **await server_info(client, s.llm_url),
        )
        servers = await local_servers({"asr": s.gemma_url, "llm": s.llm_url, "tts": s.qwen_url})
        record.start_sampling(Machine({**servers, "worker": os.getpid()}))

    async def emit(event):
        if record:
            record.event(event)
        if ctx.room.isconnected():
            await ctx.room.local_participant.publish_data(
                json.dumps(event), reliable=True, topic="voice.event"
            )

    usage = record.usage if record else None
    llm = HostedLLM(s, client, setup.instructions if setup else PROMPT, on_usage=usage)
    asr = Gemma(s, client, on_usage=usage)
    # Page every idle model back in while the cached opening plays; a cold local model took
    # 10-20 s on its first request, which stalled or failed the caller's first turn.
    warm_task = (
        asyncio.gather(llm.warm(), asr.warm(), tts.warm(), return_exceptions=True)
        if setup
        else None
    )
    engine = Engine(
        sid,
        asr,
        llm,
        tts,
        HarnessValidator(),
        playback,
        emit,
        pronounce=setup.pronounce if setup else pronounce,
        phrases=phrase_cache(tts),
        script_lines=setup.steps if setup else (),
        ends=setup.ends if setup else (),
        on_end=lambda: end("script_complete"),
        prebuffer_s=s.tts_prebuffer_ms / 1000,
    )

    async def capture(track):
        stream = rtc.AudioStream(track, sample_rate=16000, num_channels=1, capacity=50)
        vad_stream = model.stream()

        async def read_vad():
            async for event in vad_stream:
                if event.type != vad.VADEventType.INFERENCE_DONE:
                    continue
                for frame in event.frames:
                    speaking = engine.state == "speaking"
                    for result in endpoint.feed(frame.data.tobytes(), event.probability, speaking):
                        if result.kind == "speech_started":
                            await engine.event("listening_state", state="hearing_speech")
                        elif result.kind == "interrupt":
                            await engine.interrupt()
                        elif result.kind == "too_long":
                            await engine.interrupt("utterance_too_long")
                            await engine.event("error", code="utterance_too_long")
                        elif result.kind == "backchannel":
                            await engine.event(
                                "metric", name="backchannel_ms", value=result.speech_ms
                            )
                            await engine.event("listening_state", state="listening")
                        elif result.kind == "discarded":
                            await engine.say(SHORTER)
                            await engine.event("listening_state", state="listening")
                        elif result.kind == "utterance":
                            # Audio-time estimate; excludes VAD inference lag, so the
                            # measured end-to-end latency is a slight underestimate.
                            ended_at = time.time() - result.silence_ms / 1000
                            await engine.event(
                                "metric", name="endpointing_ms", value=result.silence_ms
                            )
                            await engine.submit(audio=result.audio, speech_ended_at=ended_at)
                            await engine.event("listening_state", state="listening")

        reader = asyncio.create_task(read_vad())
        try:
            async for event in stream:
                if stop.is_set():
                    break
                if reader.done():
                    await reader
                    break
                vad_stream.push_frame(event.frame)
        except asyncio.CancelledError:
            raise
        except Exception:
            await engine.event("error", code="microphone_stream_failed")
            end("microphone_stream_failed")
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
            await vad_stream.aclose()
            await stream.aclose()

    async def lost_input():
        await engine.interrupt("connection_lost")
        endpoint.reset()

    inputs = InputTracks(capture, lost_input)

    def caller_microphone(track, publication, participant) -> bool:
        return (
            participant.identity == caller
            and track.kind == rtc.TrackKind.KIND_AUDIO
            and (
                publication.source == rtc.TrackSource.SOURCE_MICROPHONE
                or participant.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP
            )
        )

    def existing_microphones():
        for participant in ctx.room.remote_participants.values():
            for publication in participant.track_publications.values():
                if publication.track and caller_microphone(
                    publication.track, publication, participant
                ):
                    yield publication.track

    def track_subscribed(track, publication, participant):
        if caller_microphone(track, publication, participant):
            inputs.subscribed(track)

    def track_unsubscribed(track, publication, participant):
        if participant.identity == caller:
            inputs.suspend_soon()

    def participant_disconnected(participant):
        if participant.identity != caller:
            return
        if channel == "browser":
            inputs.participant_left()  # a browser may reconnect
        else:
            end("caller_hung_up")

    def participant_connected(participant):
        if participant.identity == caller:
            inputs.participant_joined()

    ctx.room.on("track_subscribed", track_subscribed)
    ctx.room.on("track_unsubscribed", track_unsubscribed)
    ctx.room.on("participant_disconnected", participant_disconnected)
    ctx.room.on("participant_connected", participant_connected)
    ctx.room.on("reconnecting", lambda: inputs.suspend_soon())
    ctx.room.on(
        "reconnected", lambda: asyncio.create_task(inputs.resume(list(existing_microphones())))
    )
    ctx.room.on("disconnected", lambda *_: end("room_disconnected"))

    async def heartbeat():
        while not stop.is_set():
            if inputs.absent_for() >= 15:
                end("browser_absent")
                return
            try:
                response = await client.post(
                    f"{s.internal_api_url}/internal/sessions/{sid}",
                    headers=headers,
                    json={"joined": inputs.joined},
                    timeout=3,
                )
                if response.status_code == 404:
                    end("session_ended")  # the caller pressed End, or the session expired
                    return
                response.raise_for_status()
            except Exception:
                end("api_heartbeat_failed")
                return
            await asyncio.sleep(2)

    heartbeat_task = None
    try:
        await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
        track = rtc.LocalAudioTrack.create_audio_track("assistant", playback.source)
        await ctx.room.local_participant.publish_track(
            track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
        )
        heartbeat_task = asyncio.create_task(heartbeat())
        # Subscription can precede callback setup.
        for microphone in existing_microphones():
            inputs.subscribed(microphone)
        async with asyncio.timeout(30):
            participant = await ctx.wait_for_participant(identity=caller)
        if channel == "outbound":
            try:
                async with asyncio.timeout(RING_S + 5):
                    picked_up = await answered(ctx.room, participant, stop)
            except TimeoutError:
                picked_up = False
            if not picked_up:
                end("no_answer")
                return
        if setup is None:
            await engine.event("error", code="project_unavailable")
            end("project_unavailable")
            return
        await engine.event("listening_state", state="listening")
        await engine.open(setup.opening)
        await stop.wait()
    except BaseException as exc:
        end(f"worker_{type(exc).__name__}")
        raise
    finally:
        end("worker_exit")
        if warm_task:
            warm_task.cancel()
            await asyncio.gather(warm_task, return_exceptions=True)
        if heartbeat_task:
            heartbeat_task.cancel()
            await asyncio.gather(heartbeat_task, return_exceptions=True)
        await engine.close()
        await inputs.close()
        await tts.close()
        await playback.close()
        with suppress(Exception):
            await client.post(
                f"{s.internal_api_url}/internal/sessions/{sid}",
                headers=headers,
                json={"ended": True},
                timeout=3,
            )
        if record:
            record.write("server_end", **await server_info(client, s.llm_url))
            await record.close(reason=ended["reason"])
        await client.aclose()
        await ctx.room.disconnect()


def main():
    if s.missing() or s.voice_mode != "live":
        raise SystemExit("Live worker requires valid live configuration; check /health.")
    try:
        # Every call type is checked and pre-rendered now, so selecting one at call time
        # cannot fail on a bad line or wait for synthesis.
        setups = [call_setup(datetime.now().astimezone(), call) for call in call_types()]
    except (OSError, PolicyError) as exc:
        problems = getattr(exc, "problems", [str(exc)])
        raise SystemExit(
            f"Project {s.project_dir} failed its checks:\n" + "\n".join(f"- {p}" for p in problems)
        ) from exc
    lines = list(dict.fromkeys(line for setup in setups for line in setup.fixed_lines()))
    try:
        asyncio.run(asyncio.wait_for(prerender(lines), timeout=600))
    except Exception:
        print("Fixed phrases were not pre-rendered (is the TTS server running?); ", end="")
        print("they will be synthesized and cached on first use.")
    if s.call_records_dir:
        prune(Path(s.call_records_dir), s.call_records_days)
        print(
            f"Call records (transcripts included) go to {s.call_records_dir}/ and are kept "
            f"{s.call_records_days} days; review with: python -m voice_plane.calls"
        )
    os.environ["LIVEKIT_AGENT_NAME"] = "voice-plane"
    # Check that the bundled local Silero model loads before advertising readiness.
    silero.VAD.load(sample_rate=16000, max_buffered_speech=1)
    server = AgentServer(
        ws_url=s.livekit_url,
        api_key=s.livekit_api_key,
        api_secret=s.livekit_api_secret,
        host="127.0.0.1",
        # Production mode otherwise binds its health server to 8081, the local Gemma ASR port.
        port=0,
        num_idle_processes=1,
        log_level="WARN",  # LiveKit accepts WARN, not WARNING
    )
    server.rtc_session(entrypoint, agent_name="voice-plane", on_request=accept)
    health_tasks = set()

    async def readiness():
        async with httpx.AsyncClient(trust_env=False) as client:
            while True:
                states = await dependencies(s, client)
                try:
                    await client.post(
                        s.internal_api_url + "/internal/worker",
                        headers={"Authorization": "Bearer " + s.internal_secret},
                        json={"ready": all(v == "ready" for v in states.values())},
                        timeout=3,
                    )
                except Exception:
                    pass
                await asyncio.sleep(3)

    @server.on("worker_registered")
    def registered(*_):
        if not health_tasks:
            task = asyncio.create_task(readiness())
            health_tasks.add(task)
            task.add_done_callback(health_tasks.discard)

    # Suppress third-party request/exception logging that could contain provider content.
    for name in ("httpx", "httpcore", "livekit", "livekit.agents", "livekit.plugins.silero"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    cli.run_app(server)


if __name__ == "__main__":
    main()
