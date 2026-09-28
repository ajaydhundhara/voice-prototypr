import asyncio
import base64
import io
import json
import wave

import httpx
import pytest

from voice_plane.adapters import Gemma, HostedLLM, Qwen, decode_audio, wav_bytes


def event(data=b"\x00\x00" * 480, **kwargs):
    return {
        "event": "audio",
        "sample_rate_hz": 24000,
        "audio_encoding": "LINEAR16",
        "audio": base64.b64encode(data).decode(),
        **kwargs,
    }


async def test_gemma_request_is_reference_wav_and_preserves_hinglish(settings):
    settings.gemma_url = "http://test/asr"
    settings.gemma_model = "gemma"

    async def handler(request):
        payload = json.loads(request.content)
        audio = payload["messages"][1]["content"][1]["input_audio"]
        assert audio["format"] == "wav"
        with wave.open(io.BytesIO(base64.b64decode(audio["data"]))) as wav:
            assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (16000, 1, 2)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "मेरा budget 75 lakh है"}}]}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await Gemma(settings, client).transcribe(b"\x00\x00" * 160)
    assert result.text == "मेरा budget 75 lakh है"
    assert result.confidence is None


async def test_empty_asr_raises_without_invented_transcript(settings):
    settings.gemma_url = "http://test/asr"
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={}))
    ) as client:
        with pytest.raises(ValueError, match="empty"):
            await Gemma(settings, client).transcribe(b"\x00\x00")


def test_reference_qwen_wav_decodes_at_declared_rate():
    pcm = b"\x01\x00" * 480
    assert decode_audio(event(wav_bytes(pcm, 24000), content_type="audio/wav")).data == pcm
    with pytest.raises(ValueError, match="wav_format"):
        decode_audio(event(wav_bytes(pcm, 16000), content_type="audio/wav"))


@pytest.mark.parametrize(
    "change", [{"audio_encoding": "mulaw"}, {"sample_rate_hz": 8000}, {"audio": "!!!"}]
)
def test_invalid_tts_encoding_is_rejected(change):
    with pytest.raises(ValueError):
        decode_audio({**event(), **change})


async def test_hosted_llm_sse_tokens_and_request(settings):
    settings.llm_url = "https://test/chat"

    async def handler(request):
        payload = json.loads(request.content)
        assert payload["stream"] is True and payload["max_tokens"] == 240
        return httpx.Response(
            200, text='data: {"choices":[{"delta":{"content":"Hello."}}]}\n\ndata: [DONE]\n'
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert [t async for t in HostedLLM(settings, client).stream([])] == ["Hello."]


@pytest.mark.parametrize(
    ("body", "error"),
    [
        (
            'data: {"choices":[{"delta":{"content":"Aapka budget"},"finish_reason":"length"}]}\n',
            "llm_truncated",
        ),
        ('data: {"choices":[{"delta":{"content":"Aapka budget"}}]}\n', "llm_stream_incomplete"),
    ],
)
async def test_hosted_llm_cut_off_stream_raises_instead_of_ending(settings, body, error):
    settings.llm_url = "https://test/chat"

    async def handler(request):
        return httpx.Response(200, text=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match=error):
            [t async for t in HostedLLM(settings, client).stream([])]


async def test_hosted_llm_accepts_stop_without_done_marker(settings):
    settings.llm_url = "https://test/chat"
    body = 'data: {"choices":[{"delta":{"content":"Ji haan"},"finish_reason":"stop"}]}\n'

    async def handler(request):
        return httpx.Response(200, text=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert [t async for t in HostedLLM(settings, client).stream([])] == ["Ji haan"]


class ControlledStream(httpx.AsyncByteStream):
    def __init__(self):
        self.finish = asyncio.Event()
        self.closed = False

    async def __aiter__(self):
        yield (json.dumps(event()) + "\n").encode()
        await self.finish.wait()
        yield b'{"event":"done"}\n'

    async def aclose(self):
        self.closed = True


async def test_qwen_barge_in_closes_upstream_so_next_reply_does_not_wait(settings):
    settings.qwen_url = "http://test/tts"
    streams = []

    async def handler(request):
        stream = ControlledStream()
        streams.append(stream)
        return httpx.Response(200, stream=stream)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        tts = Qwen(settings, client)
        old = tts.stream("old")
        await anext(old)
        await old.aclose()  # barge-in; the old synthesis never reaches `done`
        new = tts.stream("new")
        await asyncio.wait_for(anext(new), 1)
        assert len(streams) == 2 and streams[0].closed and not streams[0].finish.is_set()
        streams[1].finish.set()
        await new.aclose()
        await asyncio.gather(*tts.tasks)
        assert all(stream.closed for stream in streams)
        assert not tts.poisoned and tts.last_cancel_completion_ms is not None


async def test_qwen_unconfirmed_completion_blocks_new_inference(settings):
    settings.qwen_url = "http://test/tts"
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, text=json.dumps(event()) + "\n")
        )
    ) as client:
        tts = Qwen(settings, client)
        with pytest.raises(RuntimeError):
            _ = [chunk async for chunk in tts.stream("hello")]
        assert tts.poisoned
        with pytest.raises(RuntimeError, match="restart_required"):
            await anext(tts.stream("again"))
        await tts.close()


def test_large_provider_chunk_is_accepted_and_reframed_downstream():
    one_second = b"\x00\x00" * 24000
    assert len(decode_audio(event(one_second)).data) == len(one_second)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500, text="busy"),
        httpx.Response(200, text='{"event":"error"}\n'),
        # Undecodable audio mid-stream is drained until the provider reports `done`.
        httpx.Response(
            200,
            text=json.dumps(event(audio_encoding="mulaw"))
            + "\n"
            + json.dumps(event())
            + '\n{"event":"done"}\n',
        ),
        httpx.Response(200, text='{"event":"done"}\n'),
    ],
    ids=["http_status", "provider_error", "invalid_audio", "no_audio"],
)
async def test_qwen_finished_failure_fails_one_request_without_poisoning(settings, response):
    settings.qwen_url = "http://test/tts"
    calls = 0

    async def handler(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return response
        return httpx.Response(200, text=json.dumps(event()) + '\n{"event":"done"}\n')

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        tts = Qwen(settings, client)
        with pytest.raises(RuntimeError, match="^tts_"):
            _ = [chunk async for chunk in tts.stream("first")]
        await asyncio.gather(*tts.tasks)
        assert not tts.poisoned
        assert [chunk async for chunk in tts.stream("second")]
        await tts.close()
