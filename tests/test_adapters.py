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
        assert payload["stream"] is True and payload["max_tokens"] == 400
        return httpx.Response(
            200, text='data: {"choices":[{"delta":{"content":"Hello."}}]}\n\ndata: [DONE]\n'
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert [t async for t in HostedLLM(settings, client).stream([])] == ["Hello."]


async def test_hosted_llm_sends_project_instructions_as_system_prompt(settings):
    settings.llm_url = "https://test/chat"
    sent = []

    async def handler(request):
        sent.append(json.loads(request.content)["messages"])
        return httpx.Response(
            200, text='data: {"choices":[{"delta":{"content":"Ji."}}]}\n\ndata: [DONE]\n'
        )

    history = [{"role": "user", "content": "Price kya hai?"}]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        [t async for t in HostedLLM(settings, client, "PROJECT BRIEF").stream(history)]
    assert sent == [[{"role": "system", "content": "PROJECT BRIEF"}, *history]]


async def test_llm_warm_sends_the_system_prompt_with_one_token_and_ignores_failures(settings):
    settings.llm_url = "https://test/chat"
    sent = []

    async def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await HostedLLM(settings, client, "PROJECT BRIEF").warm()
    assert sent[0]["max_tokens"] == 1
    assert sent[0]["messages"][0] == {"role": "system", "content": "PROJECT BRIEF"}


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


async def test_asr_and_tts_warm_ups_ignore_failures_and_leave_tts_usable(settings):
    settings.gemma_url = "http://test/asr"
    settings.qwen_url = "http://test/tts"
    paths = []

    async def handler(request):
        paths.append(request.url.path)
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await Gemma(settings, client).warm()
        tts = Qwen(settings, client)
        await tts.warm()
    assert paths == ["/asr", "/tts"]
    assert not tts.poisoned


async def test_llm_reports_token_usage_only_when_asked(settings):
    settings.llm_url = "https://test/chat"
    sent = []
    body = (
        'data: {"choices":[{"delta":{"content":"जी।"},"finish_reason":"stop"}]}\n'
        'data: {"choices":[],"usage":{"prompt_tokens":2950,"completion_tokens":3,'
        '"prompt_tokens_details":{"cached_tokens":2880}},"timings":{"prompt_ms":40.5,'
        '"predicted_per_second":25.0,"peak_memory":6.5}}\n'
        "data: [DONE]\n"
    )

    async def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, text=body)

    usage = []
    history = [{"role": "user", "content": "हां जी"}]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert [t async for t in HostedLLM(settings, client).stream(history)] == ["जी।"]
        llm = HostedLLM(settings, client, on_usage=usage.append)
        assert [t async for t in llm.stream(history)] == ["जी।"]
    assert "stream_options" not in sent[0]
    assert sent[1]["stream_options"] == {"include_usage": True}
    assert usage == [
        {
            "purpose": "reply",
            "request": 1,
            "messages": 2,
            "prompt_tokens": 2950,
            "cached_tokens": 2880,
            "completion_tokens": 3,
            "prompt_ms": 40.5,
            "tokens_per_s": 25.0,
            "peak_memory_gb": 6.5,
        }
    ]


async def test_asr_reports_audio_length_and_tokens(settings):
    settings.gemma_url = "http://test/asr"

    async def handler(request):
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "हां जी"}}],
                "usage": {"prompt_tokens": 115, "completion_tokens": 8},
            },
        )

    usage = []
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await Gemma(settings, client, on_usage=usage.append).transcribe(b"\x00\x00" * 16000)
    assert usage == [
        {"purpose": "asr", "audio_ms": 1000.0, "prompt_tokens": 115, "completion_tokens": 8}
    ]


async def test_reply_closed_before_usage_is_recorded_then_counted_from_the_local_server(settings):
    settings.llm_url = "http://127.0.0.1:8081/v1/chat/completions"
    sent = []
    body = "".join(
        f'data: {{"choices":[{{"delta":{{"content":"{part}"}}}}]}}\n'
        for part in ("पहला वाक्य। ", "दूसरा वाक्य। ", "तीसरा वाक्य।")
    )

    async def handler(request):
        payload = json.loads(request.content)
        sent.append(payload)
        if payload.get("stream"):
            return httpx.Response(200, text=body)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "x"}}],
                "usage": {
                    "prompt_tokens": 2900,
                    "completion_tokens": 1,
                    "prompt_tokens_details": {"cached_tokens": 2884},
                },
            },
        )

    usage = []
    history = [{"role": "user", "content": "बताइए"}]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        llm = HostedLLM(settings, client, "BRIEF", on_usage=usage.append)
        stream = llm.stream(history)
        assert await anext(stream) == "पहला वाक्य। "
        await stream.aclose()  # the speech gate stops reading at its sentence limit
        await asyncio.gather(*llm.tasks)
    assert sent[1]["max_tokens"] == 1 and sent[1]["messages"] == sent[0]["messages"]
    assert usage == [
        {
            "purpose": "reply",
            "request": 1,
            "messages": 2,
            "stream": "closed_early",
            "streamed_chars": len("पहला वाक्य। "),
        },
        {"purpose": "prompt_count", "request": 1, "prompt_tokens": 2900, "cached_tokens": 2884},
    ]


async def test_closed_reply_is_not_recounted_on_a_hosted_provider(settings):
    settings.llm_url = "https://api.example.com/v1/chat/completions"
    calls = []

    async def handler(request):
        calls.append(request)
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"जी। "}}]}\n')

    usage = []
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        llm = HostedLLM(settings, client, on_usage=usage.append)
        stream = llm.stream([{"role": "user", "content": "x"}])
        await anext(stream)
        await stream.aclose()
    assert len(calls) == 1 and not llm.tasks
    assert usage[0]["stream"] == "closed_early"
