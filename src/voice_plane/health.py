import asyncio

import httpx

from .config import Settings


async def dependencies(s: Settings, client: httpx.AsyncClient) -> dict[str, str]:
    if s.voice_mode == "fake":
        return {"providers": "fake"}

    async def probe(name: str, url: str, model: str = ""):
        try:
            headers = {"Authorization": f"Bearer {s.llm_api_key}"} if name == "llm" else {}
            response = await client.get(url, headers=headers, timeout=3)
            response.raise_for_status()
            body = response.json()
            if body.get("ok") is False or body.get("ready") is False:
                return name, "unavailable"
            # LoRA-serving TTS runners list models as "<model>+lora:<adapter>".
            loaded = [str(m).split("+lora:", 1)[0] for m in body.get("loaded_models", [])]
            if name == "qwen" and model not in loaded:
                return name, "model_not_loaded"
            if name == "llm" and "data" in body:
                if model not in [item.get("id") for item in body["data"]]:
                    return name, "model_not_found"
            return name, "ready"
        except Exception:
            return name, "unavailable"

    return dict(
        await asyncio.gather(
            probe("gemma", s.gemma_health_url, s.gemma_model),
            probe("qwen", s.qwen_health_url, s.qwen_model),
            probe("llm", s.llm_health_url, s.llm_model),
        )
    )
