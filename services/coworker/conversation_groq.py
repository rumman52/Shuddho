"""Bounded OpenAI-compatible Chat transport and the original Groq adapter."""
from __future__ import annotations

import asyncio
import codecs
import json
import math

import httpx

GROQ_ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODELS = frozenset({"openai/gpt-oss-20b"})
MAX_OUTPUT_BYTES = 16000
MAX_RESPONSE_BYTES = 1_048_576


class ChatTransportError(ValueError):
    """Safe failure envelope; upstream bodies and request material are discarded."""

    def __init__(self, *, retry_after_seconds: int | None = None, status_code: int | None = None,
                 transport_failure: bool = False, timed_out: bool = False):
        super().__init__("Chat provider could not complete the reply.")
        self.retry_after_seconds = retry_after_seconds
        self.status_code = status_code
        self.transport_failure = transport_failure
        self.timed_out = timed_out


# Preserve the original adapter's import contract.
GroqReplyError = ChatTransportError


def _retry_after(headers: httpx.Headers) -> int | None:
    try:
        value = float(headers.get("retry-after", ""))
    except (TypeError, ValueError):
        return None
    return min(3600, max(0, math.ceil(value))) if math.isfinite(value) else None


def _usage_tokens(value) -> int | None:
    """Only a consistent total including all completion tokens permits settlement."""
    if not isinstance(value, dict):
        return None
    prompt, completion, total = (value.get(key) for key in (
        "prompt_tokens", "completion_tokens", "total_tokens",
    ))
    if any(type(item) is not int or item < 0 for item in (prompt, completion, total)):
        return None
    if total < 1 or total != prompt + completion:
        return None
    details = value.get("completion_tokens_details")
    if details is not None:
        if not isinstance(details, dict):
            return None
        reasoning = details.get("reasoning_tokens")
        if reasoning is not None and (type(reasoning) is not int or not 0 <= reasoning <= completion):
            return None
    return total


def _choice(value) -> dict:
    if not isinstance(value, dict) or ("index" in value and
            (type(value["index"]) is not int or value["index"] != 0)):
        raise ChatTransportError()
    return value


def _visible_content(value) -> str | None:
    if (not isinstance(value, dict) or value.get("role") not in (None, "assistant")
            or value.get("tool_calls") not in (None, [])
            or value.get("function_call") is not None
            or value.get("refusal") not in (None, "")
            or value.get("reasoning") not in (None, "")
            or value.get("reasoning_content") not in (None, "")):
        raise ChatTransportError()
    content = value.get("content")
    if content is not None and not isinstance(content, str):
        raise ChatTransportError()
    return content


class BoundedChatModel:
    endpoint: str
    key_setting: str

    def __init__(self, settings, transport=None):
        self.settings = settings
        self.transport = transport
        # This receipt belongs to this attempt, never to a shared service/client.
        self.usage_tokens: int | None = None

    def for_attempt(self):
        return type(self)(self.settings, self.transport)

    @property
    def timeout(self):
        return self.settings.free_chat_timeout_seconds

    def _payload(self, messages, *, stream: bool) -> dict:
        raise NotImplementedError

    def _client(self):
        timeout = self.timeout
        return httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=min(5.0, timeout)),
            transport=self.transport, follow_redirects=False, trust_env=False,
        )

    def _headers(self, *, stream: bool) -> dict:
        return {
            "Authorization": f"Bearer {getattr(self.settings, self.key_setting)}",
            "Accept": "text/event-stream" if stream else "application/json",
        }

    async def generate(self, messages):
        self.usage_tokens = None
        payload = self._payload(messages, stream=False)
        try:
            async with asyncio.timeout(self.timeout):
                async with self._client() as client:
                    async with client.stream("POST", self.endpoint, headers=self._headers(stream=False), json=payload) as response:
                        if response.status_code != 200:
                            raise ChatTransportError(status_code=response.status_code,
                                                     retry_after_seconds=_retry_after(response.headers))
                        if "application/json" not in response.headers.get("content-type", "").lower():
                            raise ChatTransportError()
                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                                raise ChatTransportError()
                            body.extend(chunk)
            envelope = json.loads(body)
            if not isinstance(envelope, dict) or envelope.get("error") is not None:
                raise ChatTransportError()
            choices = envelope.get("choices")
            if not isinstance(choices, list) or len(choices) != 1:
                raise ChatTransportError()
            choice = _choice(choices[0])
            if choice.get("finish_reason") != "stop":
                raise ChatTransportError()
            content = _visible_content(choice.get("message"))
            if not content or not content.strip() or len(content.encode("utf-8")) > MAX_OUTPUT_BYTES:
                raise ChatTransportError()
            self.usage_tokens = _usage_tokens(envelope.get("usage"))
            return content.strip()
        except ChatTransportError:
            raise
        except (TimeoutError, httpx.TimeoutException):
            raise ChatTransportError(timed_out=True) from None
        except httpx.HTTPError:
            raise ChatTransportError(transport_failure=True) from None
        except (ValueError, UnicodeError, TypeError):
            raise ChatTransportError() from None

    async def stream(self, messages):
        self.usage_tokens = None
        payload = self._payload(messages, stream=True)
        response_bytes = output_bytes = 0
        finished = done = usage_seen = has_visible_text = False
        measured_tokens = None
        measurement_seen = measurement_untrusted = False
        data_lines: list[str] = []
        buffer = ""
        decoder = codecs.getincrementaldecoder("utf-8")("strict")

        def measure_usage(receipt):
            nonlocal measured_tokens, measurement_seen, measurement_untrusted
            tokens = _usage_tokens(receipt)
            # A later measurement cannot erase an invalid or contradictory one.
            # Keep the full reservation whenever the actual total is ambiguous.
            if tokens is None or (measurement_seen and measured_tokens != tokens):
                measurement_untrusted = True
            if not measurement_seen:
                measured_tokens = tokens
            measurement_seen = True

        try:
            async with asyncio.timeout(self.timeout):
                async with self._client() as client:
                    async with client.stream("POST", self.endpoint, headers=self._headers(stream=True), json=payload) as response:
                        if response.status_code != 200:
                            raise ChatTransportError(status_code=response.status_code,
                                                     retry_after_seconds=_retry_after(response.headers))
                        if "text/event-stream" not in response.headers.get("content-type", "").lower():
                            raise ChatTransportError()
                        async for chunk in response.aiter_bytes():
                            response_bytes += len(chunk)
                            if response_bytes > MAX_RESPONSE_BYTES:
                                raise ChatTransportError()
                            buffer += decoder.decode(chunk)
                            while "\n" in buffer:
                                line, buffer = buffer.split("\n", 1)
                                line = line.removesuffix("\r")
                                if line.startswith("data:"):
                                    data_lines.append(line[5:].lstrip())
                                    continue
                                if line or not data_lines:
                                    continue
                                data = "\n".join(data_lines)
                                data_lines.clear()
                                if data == "[DONE]":
                                    done = True
                                    break
                                envelope = json.loads(data)
                                if not isinstance(envelope, dict) or envelope.get("error") is not None:
                                    raise ChatTransportError()
                                choices = envelope.get("choices")
                                if not isinstance(choices, list) or len(choices) not in (0, 1):
                                    raise ChatTransportError()
                                if not choices:
                                    if not finished or usage_seen or not isinstance(envelope.get("usage"), dict):
                                        raise ChatTransportError()
                                    usage_seen = True
                                    measure_usage(envelope["usage"])
                                    continue
                                if finished:
                                    raise ChatTransportError()
                                choice = _choice(choices[0])
                                reason = choice.get("finish_reason")
                                if reason not in (None, "stop"):
                                    raise ChatTransportError()
                                content = _visible_content(choice.get("delta"))
                                if content:
                                    output_bytes += len(content.encode("utf-8"))
                                    if output_bytes > MAX_OUTPUT_BYTES:
                                        raise ChatTransportError()
                                    has_visible_text = has_visible_text or bool(content.strip())
                                    yield content
                                if reason == "stop":
                                    finished = True
                                    # Groq may include its measured usage on the
                                    # terminal chunk rather than a separate trailer.
                                    extra = envelope.get("x_groq")
                                    for terminal_usage in (envelope.get("usage"),
                                            extra.get("usage") if isinstance(extra, dict) else None):
                                        if terminal_usage is not None:
                                            if not isinstance(terminal_usage, dict):
                                                raise ChatTransportError()
                                            measure_usage(terminal_usage)
                            if done:
                                break
            if not done or not finished or not has_visible_text:
                raise ChatTransportError()
            self.usage_tokens = None if measurement_untrusted else measured_tokens
        except ChatTransportError:
            raise
        except (TimeoutError, httpx.HTTPError, ValueError, UnicodeError, TypeError):
            raise ChatTransportError() from None


class FreeChatModel(BoundedChatModel):
    def _validate(self, messages):
        if (getattr(self.settings, "chat_provider", None) == "disabled"
                or not getattr(self.settings, self.key_setting).strip()
                or not 0 < self.timeout <= 60
                or not 1 <= self.settings.free_chat_max_output_tokens <= 1024):
            raise ChatTransportError()
        # Free context is a fixed system policy and exactly the selected current
        # user turn. This is a second allowlist boundary immediately before JSON.
        if (not isinstance(messages, list) or len(messages) != 2
                or [item.get("role") if isinstance(item, dict) else None for item in messages] != ["system", "user"]
                or any(set(item) != {"role", "content"} or not isinstance(item["content"], str)
                       or not item["content"].strip() for item in messages)):
            raise ChatTransportError()
        if len(json.dumps(messages, ensure_ascii=False).encode("utf-8")) > self.settings.free_chat_max_input_bytes:
            raise ChatTransportError()


class GroqReplyModel(FreeChatModel):
    endpoint = GROQ_ENDPOINT
    key_setting = "groq_api_key"

    def _payload(self, messages, *, stream: bool) -> dict:
        self._validate(messages)
        if not self.settings.groq_free_account_verified or self.settings.groq_model not in GROQ_MODELS:
            raise ChatTransportError()
        payload = {
            "model": self.settings.groq_model,
            "messages": messages,
            "stream": stream,
            "include_reasoning": False,
            "max_completion_tokens": self.settings.free_chat_max_output_tokens,
            "temperature": 0.4,
        }
        if stream:
            payload["stream_options"] = {"include_usage": True}
        return payload
