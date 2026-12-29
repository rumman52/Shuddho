"""Fixed text-only routes. Keys, hosts and model IDs never come from a message."""
from __future__ import annotations

import json

from .conversation_groq import BoundedChatModel, ChatTransportError, FreeChatModel, GroqReplyModel


class GeminiFreeChat(FreeChatModel):
    endpoint = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    key_setting = "gemini_free_api_key"
    model_id = "gemini-3.1-flash-lite"

    def _payload(self, messages, *, stream: bool) -> dict:
        self._validate(messages)
        if not self.settings.gemini_free_account_verified:
            raise ChatTransportError()
        return {
            "model": self.model_id, "messages": messages, "stream": stream,
            "max_tokens": self.settings.free_chat_max_output_tokens,
            "reasoning_effort": "minimal",
        }


class OpenRouterFreeChat(FreeChatModel):
    endpoint = "https://openrouter.ai/api/v1/chat/completions"
    key_setting = "openrouter_api_key"
    model_id = "openrouter/free"

    def _payload(self, messages, *, stream: bool) -> dict:
        self._validate(messages)
        if not self.settings.openrouter_free_account_verified:
            raise ChatTransportError()
        return {
            "model": self.model_id, "messages": messages, "stream": stream,
            "max_tokens": self.settings.free_chat_max_output_tokens,
            "provider": {"allow_fallbacks": False, "max_price": {"prompt": 0, "completion": 0, "request": 0}},
            "reasoning": {"exclude": True},
        }


class GrokPremiumChat(BoundedChatModel):
    endpoint = "https://api.x.ai/v1/chat/completions"
    key_setting = "xai_api_key"
    model_id = "grok-4.7"

    @property
    def timeout(self):
        return min(60, self.settings.model_timeout_seconds)

    def _payload(self, messages, *, stream: bool) -> dict:
        from .conversation_replies import MAX_CONTEXT_BYTES, MAX_OUTPUT_TOKENS

        if ("grok" not in self.settings.premium_chat_providers()
                or not isinstance(messages, list) or len(messages) < 2
                or any(not isinstance(item, dict) or set(item) != {"role", "content"}
                       or item["role"] not in {"system", "assistant", "user"}
                       or not isinstance(item["content"], str) for item in messages)
                or messages[0]["role"] != "system" or messages[-1]["role"] != "user"
                or len(json.dumps(messages, ensure_ascii=False).encode()) > MAX_CONTEXT_BYTES):
            raise ChatTransportError()
        return {
            "model": self.model_id, "messages": messages, "stream": stream,
            "max_completion_tokens": MAX_OUTPUT_TOKENS, "reasoning_effort": "low",
        }


FREE_ADAPTERS = {"groq": GroqReplyModel, "gemini": GeminiFreeChat, "openrouter": OpenRouterFreeChat}
