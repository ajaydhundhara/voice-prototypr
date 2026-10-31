import re
from urllib.parse import urlparse

from pydantic_settings import BaseSettings, SettingsConfigDict

E164 = re.compile(r"\+[1-9][0-9]{6,14}")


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
    # Optional projects/<tenant>/<project> directory; empty keeps the generic demo prompt.
    project_dir: str = ""
    vad_pre_roll_ms: int = 300
    vad_min_speech_ms: int = 150
    vad_silence_ms: int = 600
    vad_max_utterance_ms: int = 30000
    vad_barge_in_ms: int = 200
    # While the agent speaks, contiguous caller speech needed to interrupt it; shorter speech
    # that ends while the agent is still speaking is a backchannel and is ignored.
    vad_backchannel_ms: int = 700
    # Audio gathered before a reply sentence plays while the reply model is still writing; both
    # share the GPU, and without it synthesis fell behind real time and playback broke mid-word.
    tts_prebuffer_ms: int = 500
    # Local per-call records (transcript, timings, tokens, machine load) for review; empty
    # disables them. They hold caller speech as text, so they are pruned after the retention
    # period and never written to logs.
    call_records_dir: str = ""
    call_records_days: int = 7
    # Phone calls through a Twilio Elastic SIP trunk and LiveKit SIP (docs/telephony.md).
    # The Twilio number, E.164; empty means no phone calls are set up.
    phone_number: str = ""
    # Comma-separated E.164 numbers that may call in and be dialed; nobody else, either way.
    phone_allowed_numbers: str = ""
    # Call type for incoming calls (an id from tenant.yaml); empty uses the default.
    phone_inbound_call: str = ""
    # Outgoing calls only: the trunk's Termination SIP URI and its credential list entry.
    twilio_termination_uri: str = ""
    twilio_sip_username: str = ""
    twilio_sip_password: str = ""

    def phone_allowed(self) -> set[str]:
        return {n.strip() for n in self.phone_allowed_numbers.split(",") if n.strip()}

    def missing(self) -> list[str]:
        missing = []
        # Empty means open access: anyone who can reach the page may start a session.
        if self.demo_access_code and len(self.demo_access_code) < 16:
            missing.append("demo_access_code (minimum 16 characters, or empty for open access)")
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
            and self.vad_barge_in_ms <= self.vad_backchannel_ms <= 2000
            and 100 <= self.vad_silence_ms <= 2000
            and 1000 <= self.vad_max_utterance_ms <= 60000
        ):
            missing.append("vad timing limits")
        if not 0 <= self.tts_prebuffer_ms <= 2000:
            missing.append("tts_prebuffer_ms (0 to 2000)")
        if not 1 <= self.call_records_days <= 90:
            missing.append("call_records_days (1 to 90)")
        if self.phone_number and not E164.fullmatch(self.phone_number):
            missing.append("phone_number (E.164, e.g. +14155550100)")
        if any(not E164.fullmatch(n) for n in self.phone_allowed()):
            missing.append("phone_allowed_numbers (comma-separated E.164 numbers)")
        if not re.fullmatch(r"[a-z0-9-]*", self.phone_inbound_call):
            missing.append("phone_inbound_call (a call type id)")
        if self.twilio_termination_uri and not (
            self.twilio_termination_uri.endswith(".pstn.twilio.com")
            and self.twilio_sip_username
            and self.twilio_sip_password
        ):
            missing.append(
                "twilio_termination_uri (<name>.pstn.twilio.com) with twilio_sip_username "
                "and twilio_sip_password"
            )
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
