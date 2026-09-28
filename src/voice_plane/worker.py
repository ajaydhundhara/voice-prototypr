"""LiveKit Agents dispatch lifecycle with explicitly controlled audio/VAD/ASR pipeline."""

import asyncio
import logging
import os
import time
from contextlib import suppress

import httpx
from livekit import rtc
from livekit.agents import AgentServer, AutoSubscribe, JobContext, JobRequest, cli, vad
from livekit.plugins import silero

from .adapters import Gemma, HostedLLM, Qwen
from .config import Settings
from .contracts import PCM
from .endpoint import Endpointer
from .engine import DISCLOSURE, SHORTER, Engine
from .health import dependencies
from .inputs import InputTracks
from .speech import HarnessValidator

s = Settings()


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


async def accept(request: JobRequest):
    sid = request.job.metadata
    # Only accept a dispatch tied to the current server-side reservation.
    if len(sid) != 32 or request.job.room.name != "voice-" + sid:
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

    sid = ctx.job.metadata
    stop = asyncio.Event()
    client = httpx.AsyncClient(timeout=15, trust_env=False)
    tts = Qwen(s, client)
    playback = LivePlayback()
    endpoint = Endpointer(s)
    model = silero.VAD.load(sample_rate=16000, max_buffered_speech=1)
    headers = {"Authorization": "Bearer " + s.internal_secret}

    async def emit(event):
        if ctx.room.isconnected():
            await ctx.room.local_participant.publish_data(
                json.dumps(event), reliable=True, topic="voice.event"
            )

    engine = Engine(
        sid, Gemma(s, client), HostedLLM(s, client), tts, HarnessValidator(), playback, emit
    )

    async def capture(track):
        stream = rtc.AudioStream(track, sample_rate=16000, num_channels=1, capacity=50)
        vad_stream = model.stream()

        async def read_vad():
            async for event in vad_stream:
                if event.type != vad.VADEventType.INFERENCE_DONE:
                    continue
                for frame in event.frames:
                    for result in endpoint.feed(frame.data.tobytes(), event.probability):
                        if result.kind == "speech_started":
                            await engine.event("listening_state", state="hearing_speech")
                        elif result.kind == "interrupt":
                            await engine.interrupt()
                        elif result.kind == "too_long":
                            await engine.interrupt("utterance_too_long")
                            await engine.event("error", code="utterance_too_long")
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
            stop.set()
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
            await vad_stream.aclose()
            await stream.aclose()

    async def lost_input():
        await engine.interrupt("connection_lost")
        endpoint.reset()

    inputs = InputTracks(capture, lost_input)

    def browser_microphone(track, publication, participant) -> bool:
        return (
            participant.identity == "browser-" + sid
            and track.kind == rtc.TrackKind.KIND_AUDIO
            and publication.source == rtc.TrackSource.SOURCE_MICROPHONE
        )

    def existing_microphones():
        for participant in ctx.room.remote_participants.values():
            for publication in participant.track_publications.values():
                if publication.track and browser_microphone(
                    publication.track, publication, participant
                ):
                    yield publication.track

    def track_subscribed(track, publication, participant):
        if browser_microphone(track, publication, participant):
            inputs.subscribed(track)

    def track_unsubscribed(track, publication, participant):
        if participant.identity == "browser-" + sid:
            inputs.suspend_soon()

    def participant_disconnected(participant):
        if participant.identity == "browser-" + sid:
            inputs.participant_left()

    def participant_connected(participant):
        if participant.identity == "browser-" + sid:
            inputs.participant_joined()

    ctx.room.on("track_subscribed", track_subscribed)
    ctx.room.on("track_unsubscribed", track_unsubscribed)
    ctx.room.on("participant_disconnected", participant_disconnected)
    ctx.room.on("participant_connected", participant_connected)
    ctx.room.on("reconnecting", lambda: inputs.suspend_soon())
    ctx.room.on(
        "reconnected", lambda: asyncio.create_task(inputs.resume(list(existing_microphones())))
    )
    ctx.room.on("disconnected", lambda *_: stop.set())

    async def heartbeat():
        while not stop.is_set():
            if inputs.absent_for() >= 15:
                stop.set()
                return
            try:
                response = await client.post(
                    f"{s.internal_api_url}/internal/sessions/{sid}",
                    headers=headers,
                    json={"joined": inputs.joined},
                    timeout=3,
                )
                response.raise_for_status()
            except Exception:
                stop.set()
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
            await ctx.wait_for_participant(identity="browser-" + sid)
        await engine.event("listening_state", state="listening")
        await engine.say(DISCLOSURE)
        await stop.wait()
    finally:
        stop.set()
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
        await client.aclose()
        await ctx.room.disconnect()


def main():
    if s.missing() or s.voice_mode != "live":
        raise SystemExit("Live worker requires valid live configuration; check /health.")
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
