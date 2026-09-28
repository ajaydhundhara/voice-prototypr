from urllib.parse import urlparse

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    voice_mode: str = "fake"
    public_origin: str = "http://localhost:8000"
    demo_access_code: str = ""
    internal_secret: str = ""
    internal_api_url: str = "http://127.0.0.1:8000"
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    gemma_url: str = ""
    gemma_health_url: str = ""
    gemma_model: str = ""
    llm_url: str = ""
    llm_health_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    qwen_url: str = ""
    qwen_health_url: str = ""
    qwen_model: str = ""
    qwen_voice: str = ""
    vad_pre_roll_ms: int = 300
    vad_min_speech_ms: int = 150
    vad_silence_ms: int = 600
    vad_max_utterance_ms: int = 30000
    vad_barge_in_ms: int = 200

    def missing(self) -> list[str]:
        missing = []
        if len(self.demo_access_code) < 16:
            missing.append("demo_access_code (minimum 16 characters)")
        if len(self.internal_secret) < 32:
            missing.append("internal_secret (minimum 32 characters)")
        if self.voice_mode not in {"fake", "live"}:
            missing.append("voice_mode (fake or live)")
        origin = urlparse(self.public_origin)
        if origin.scheme not in {"http", "https"} or not origin.netloc or origin.path:
            missing.append("public_origin (exact origin, no path)")
        if origin.scheme == "http" and origin.hostname not in {"localhost", "127.0.0.1"}:
            missing.append("public_origin (HTTPS required remotely)")
        if not (
            0 <= self.vad_pre_roll_ms <= 1000
            and 0 < self.vad_min_speech_ms <= self.vad_barge_in_ms <= 1000
            and 100 <= self.vad_silence_ms <= 2000
            and 1000 <= self.vad_max_utterance_ms <= 60000
        ):
            missing.append("vad timing limits")
        if self.voice_mode == "live":
            for key in (
                "livekit_url",
                "livekit_api_key",
                "livekit_api_secret",
                "gemma_url",
                "gemma_health_url",
                "gemma_model",
                "llm_url",
                "llm_health_url",
                "llm_api_key",
                "llm_model",
                "qwen_url",
                "qwen_health_url",
                "qwen_model",
                "qwen_voice",
            ):
                if not getattr(self, key):
                    missing.append(key)
        return missing
