import os
from dataclasses import dataclass

import httpx
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from openai import APIConnectionError


@dataclass(frozen=True)
class ChatProvider:
    name: str
    model: str
    api_key: str

    def client(self):
        if self.name == "gemini":
            return ChatGoogleGenerativeAI(
                api_key=self.api_key,
                model=self.model,
                vertexai=False,
                use_interactions_api=False,
                temperature=float(os.getenv("GEMINI_TEMPERATURE", "1.0")),
                timeout=20,
                max_retries=0,
            )
        return ChatOpenAI(
            api_key=self.api_key,
            model=self.model,
            base_url=os.getenv("SARVAM_CHAT_BASE", "https://api.sarvam.ai/v2"),
            use_responses_api=False,
            include_response_headers=True,
            temperature=float(os.getenv("SARVAM_TEMPERATURE", "0.3")),
            timeout=20,
            max_retries=0,
        )


def configured_chat_providers():
    choices = (
        ("gemini", "GEMINI_MODEL", "gemini-3.5-flash-lite", "GEMINI_API_KEY"),
        ("sarvam", "SARVAM_MODEL", "sarvam-105b-conversations", "SARVAM_API_KEY"),
    )
    return [
        ChatProvider(name, os.getenv(model_setting) or default_model, key)
        for name, model_setting, default_model, key_setting in choices
        if (key := os.getenv(key_setting, "").strip())
    ]


def exception_chain(error):
    while error is not None:
        yield error
        error = error.__cause__


def provider_status(error):
    for upstream in exception_chain(error):
        status = getattr(upstream, "status_code", None) or getattr(upstream, "code", None)
        if isinstance(upstream, httpx.HTTPStatusError):
            status = upstream.response.status_code
        if isinstance(status, int):
            return status
    return None


def invalid_credentials(error):
    if provider_status(error) in (401, 403):
        return True
    for upstream in exception_chain(error):
        details = getattr(upstream, "details", None)
        if isinstance(details, dict):
            details = details.get("error", details).get("details", [])
        if isinstance(details, list) and any(isinstance(item, dict) and item.get("reason") == "API_KEY_INVALID"
                                             for item in details):
            return True
    return False


def can_fallback(error):
    status = provider_status(error)
    if invalid_credentials(error):
        return True
    if status is not None:
        return status in (402, 404, 408, 429) or 500 <= status <= 599
    return any(isinstance(upstream, (APIConnectionError, httpx.TransportError, TimeoutError, ConnectionError))
               for upstream in exception_chain(error))
