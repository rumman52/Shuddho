"""The free Chat adapter uses only the approved, bounded HTTP transport."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from services.coworker.conversation_groq import GROQ_ENDPOINT, GroqReplyError, GroqReplyModel


def settings(**changes):
    return SimpleNamespace(**{
        "groq_api_key": "fixture-only-groq",
        "groq_free_account_verified": True,
        "groq_model": "openai/gpt-oss-20b",
        "free_chat_max_input_bytes": 4096,
        "free_chat_max_output_tokens": 1024,
        "free_chat_timeout_seconds": 45,
        **changes,
    })


MESSAGES = [{"role": "system", "content": "Reply with visible text only."},
            {"role": "user", "content": "বাংলায় একটি উত্তর দিন।"}]
USAGE = {"prompt_tokens": 30, "completion_tokens": 12, "total_tokens": 42,
         "completion_tokens_details": {"reasoning_tokens": 4}}


def envelope(text="বাংলা উত্তর", **message_changes):
    return {"choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": text, **message_changes}}],
            "usage": USAGE}


def sse(*frames, done=True):
    body = "".join("data: " + json.dumps(frame, ensure_ascii=False) + "\n\n" for frame in frames)
    return (body + ("data: [DONE]\n\n" if done else "")).encode("utf-8")


START = {"choices": [{"index": 0, "delta": {"role": "assistant", "content": "বাংলা "},
                       "finish_reason": None}]}
STOP = {"choices": [{"index": 0, "delta": {"content": "উত্তর"}, "finish_reason": "stop"}]}
TRAILER = {"choices": [], "usage": USAGE}


def test_groq_unverified_key_never_dispatches():
    model = GroqReplyModel(settings(groq_free_account_verified=False),
                           httpx.MockTransport(lambda _: pytest.fail("unverified dispatch")))
    with pytest.raises(GroqReplyError):
        asyncio.run(model.generate(MESSAGES))


def test_groq_generate_uses_fixed_provider_and_visible_text_only():
    requests = []

    def respond(request):
        requests.append(request)
        assert str(request.url) == GROQ_ENDPOINT
        assert request.headers["authorization"] == "Bearer fixture-only-groq"
        payload = json.loads(request.content)
        assert payload["model"] == "openai/gpt-oss-20b"
        assert payload["include_reasoning"] is False
        assert payload["max_completion_tokens"] == 1024
        assert payload["stream"] is False
        assert payload["messages"] == MESSAGES
        assert not {"tools", "tool_choice", "thinking", "reasoning_format", "store"} & payload.keys()
        return httpx.Response(200, json=envelope())

    model = GroqReplyModel(settings(), httpx.MockTransport(respond))
    assert asyncio.run(model.generate(MESSAGES)) == "বাংলা উত্তর"
    assert model.usage_tokens == 42
    assert len(requests) == 1


def test_groq_stream_handles_split_utf8_and_one_usage_receipt():
    calls = []

    class Bytes(httpx.AsyncByteStream):
        async def __aiter__(self):
            body = sse(START, STOP, TRAILER)
            for index in range(0, len(body), 7):
                yield body[index:index + 7]

    def respond(request):
        calls.append(request)
        payload = json.loads(request.content)
        assert payload["stream"] is True
        assert payload["stream_options"] == {"include_usage": True}
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Bytes())

    model = GroqReplyModel(settings(), httpx.MockTransport(respond))

    async def collect():
        return [part async for part in model.stream(MESSAGES)]

    assert asyncio.run(collect()) == ["বাংলা ", "উত্তর"]
    assert model.usage_tokens == 42
    assert len(calls) == 1


@pytest.mark.parametrize("payload", [
    envelope(""), envelope("x", tool_calls=[{"name": "send"}]),
    envelope("x", function_call={}), envelope("x", reasoning="private thought"),
    envelope("x", reasoning_content="private thought"), envelope("x", role="tool"),
    {"choices": []}, {"choices": [envelope()["choices"][0]] * 2},
    {"choices": [{"index": 0, "message": {"content": "partial"}, "finish_reason": "length"}]},
])
def test_groq_rejects_nonterminal_or_nontext_answers(payload):
    model = GroqReplyModel(settings(), httpx.MockTransport(lambda _: httpx.Response(200, json=payload)))
    with pytest.raises(GroqReplyError):
        asyncio.run(model.generate(MESSAGES))
    assert model.usage_tokens is None


@pytest.mark.parametrize("body", [
    sse(START, done=True), sse(START, STOP, done=False),
    sse(START, STOP, STOP), sse(START, TRAILER, STOP), sse(START, STOP, TRAILER, TRAILER),
    sse({"choices": [{"index": 0, "delta": {"content": " \n\t"}, "finish_reason": "stop"}]}),
    sse({"choices": [{"index": 0, "delta": {"reasoning": "private"}, "finish_reason": None}]}, STOP),
    sse({"choices": [{"index": 0, "delta": {"tool_calls": [{}]}, "finish_reason": None}]}, STOP),
    b"data: not-json\n\n", b"data: [DONE]\n\n",
])
def test_groq_rejects_malformed_streams_without_trusting_usage(body):
    model = GroqReplyModel(settings(), httpx.MockTransport(lambda _: httpx.Response(
        200, headers={"content-type": "text/event-stream"}, content=body)))

    async def collect():
        return [part async for part in model.stream(MESSAGES)]

    with pytest.raises(GroqReplyError):
        asyncio.run(collect())
    assert model.usage_tokens is None


@pytest.mark.parametrize("streaming", [False, True])
def test_groq_429_and_redirect_never_retry_or_retain_diagnostics(streaming):
    for status in (429, 307):
        calls = []

        def respond(request):
            calls.append(request)
            return httpx.Response(status, headers={"retry-after": "25", "location": "https://elsewhere.invalid/"},
                                  text="fixture-only-groq and private prompt")

        model = GroqReplyModel(settings(), httpx.MockTransport(respond))

        async def invoke():
            if streaming:
                return [part async for part in model.stream(MESSAGES)]
            return await model.generate(MESSAGES)

        with pytest.raises(GroqReplyError) as error:
            asyncio.run(invoke())
        assert "private" not in str(error.value) and "fixture-only" not in str(error.value)
        assert error.value.retry_after_seconds == 25
        assert len(calls) == 1


def test_groq_payload_budget_counts_bangla_utf8_and_rejects_extra_roles():
    calls = []
    model = GroqReplyModel(settings(free_chat_max_input_bytes=100), httpx.MockTransport(
        lambda request: calls.append(request) or httpx.Response(200, json=envelope())))
    with pytest.raises(GroqReplyError):
        asyncio.run(model.generate(MESSAGES))
    with pytest.raises(GroqReplyError):
        asyncio.run(model.generate([{"role": "system", "content": "x"}, {"role": "tool", "content": "x"}]))
    assert calls == []


def test_groq_attempt_receipts_are_not_shared():
    configured = GroqReplyModel(settings(), httpx.MockTransport(lambda _: httpx.Response(200, json=envelope())))
    first, second = configured.for_attempt(), configured.for_attempt()
    assert first is not second and first is not configured
    assert asyncio.run(first.generate(MESSAGES)) == "বাংলা উত্তর"
    assert first.usage_tokens == 42
    assert second.usage_tokens is None and configured.usage_tokens is None


def test_untrustworthy_usage_is_not_refunded():
    payload = envelope()
    payload["usage"] = {"prompt_tokens": 30, "completion_tokens": 12, "total_tokens": 1}
    model = GroqReplyModel(settings(), httpx.MockTransport(lambda _: httpx.Response(200, json=payload)))
    assert asyncio.run(model.generate(MESSAGES)) == "বাংলা উত্তর"
    assert model.usage_tokens is None


@pytest.mark.parametrize("terminal_usage,extra_usage,trailer_usage,expected", [
    (USAGE, None, USAGE, 42),
    (USAGE, None, {"prompt_tokens": 1, "completion_tokens": 0, "total_tokens": 1}, None),
    ({"total_tokens": 1}, None, USAGE, None),
    (USAGE, None, {"total_tokens": 1}, None),
    (USAGE, USAGE, None, 42),
    (USAGE, {"prompt_tokens": 1, "completion_tokens": 0, "total_tokens": 1}, None, None),
    ({"total_tokens": 1}, USAGE, None, None),
    (USAGE, {"total_tokens": 1}, None, None),
    (None, USAGE, None, 42),
])
def test_stream_usage_receipts_must_all_agree_before_refund(terminal_usage, extra_usage, trailer_usage, expected):
    terminal = {"choices": STOP["choices"]}
    if terminal_usage is not None:
        terminal["usage"] = terminal_usage
    if extra_usage is not None:
        terminal["x_groq"] = {"usage": extra_usage}
    frames = [START, terminal]
    if trailer_usage is not None:
        frames.append({"choices": [], "usage": trailer_usage})
    model = GroqReplyModel(settings(), httpx.MockTransport(lambda _: httpx.Response(
        200, headers={"content-type": "text/event-stream"}, content=sse(*frames))))

    async def collect():
        return "".join([part async for part in model.stream(MESSAGES)])

    assert asyncio.run(collect()) == "বাংলা উত্তর"
    assert model.usage_tokens == expected


def test_groq_total_deadline_covers_a_stalled_stream():
    class Stalled(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield sse(START, done=False)
            await asyncio.sleep(1)
            yield sse(STOP)

    model = GroqReplyModel(settings(free_chat_timeout_seconds=0.01), httpx.MockTransport(lambda _: httpx.Response(
        200, headers={"content-type": "text/event-stream"}, stream=Stalled())))

    async def collect():
        return [part async for part in model.stream(MESSAGES)]

    with pytest.raises(GroqReplyError):
        asyncio.run(collect())
    assert model.usage_tokens is None


@pytest.mark.parametrize("streaming", [False, True])
def test_groq_rejects_wrong_content_type_before_reading_private_body(streaming):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, headers={"content-type": "text/html"}, text="PRIVATE PROXY BODY")

    model = GroqReplyModel(settings(), httpx.MockTransport(respond))

    async def invoke():
        if streaming:
            return [part async for part in model.stream(MESSAGES)]
        return await model.generate(MESSAGES)

    with pytest.raises(GroqReplyError) as error:
        asyncio.run(invoke())
    assert "PRIVATE" not in str(error.value)
    assert len(calls) == 1 and model.usage_tokens is None
