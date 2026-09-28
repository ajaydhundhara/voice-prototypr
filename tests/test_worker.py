from livekit.agents.worker import ServerEnvOption

from voice_plane import worker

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


def test_worker_builds_for_production_start_beside_local_asr(monkeypatch, settings):
    started = []
    monkeypatch.setattr(worker, "s", settings.model_copy(update=LIVE))
    monkeypatch.setattr(worker.silero.VAD, "load", lambda **_: None)
    monkeypatch.setattr(worker.cli, "run_app", started.append)
    monkeypatch.setenv("LIVEKIT_AGENT_NAME", "")  # main() sets it; restored afterwards
    worker.main()  # raised ValueError when the log level was "WARNING"
    (server,) = started
    # `start` is production mode, whose default health-server port 8081 is Gemma's.
    assert ServerEnvOption.getvalue(server._port, devmode=False) == 0
