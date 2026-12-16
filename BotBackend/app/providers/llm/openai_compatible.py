"""Generic OpenAI-compatible HTTP LLM adapter (supports LM Studio, vLLM, OpenRouter, DeepSeek, etc.)."""

from __future__ import annotations

import os
from typing import Any

import httpx

from app.config import settings
from app.core.exceptions import ProviderError
from app.providers.llm.base import LLMProvider, LLMReply


def resolve_env_secret(api_key_env: str | None, fallback_attr: str | None = None) -> str:
    """Resolve an API key dynamically from os.environ or live settings without caching."""
    if api_key_env:
        env_val = os.environ.get(api_key_env)
        if env_val is not None and env_val.strip():
            return env_val.strip()
        cfg_val = getattr(settings, api_key_env, "")
        if isinstance(cfg_val, str) and cfg_val.strip():
            return cfg_val.strip()
        return ""

    if fallback_attr:
        cfg_val = getattr(settings, fallback_attr, "")
        if isinstance(cfg_val, str) and cfg_val.strip():
            return cfg_val.strip()
        env_val = os.environ.get(fallback_attr, "")
        if env_val.strip():
            return env_val.strip()
    return ""


class OpenAICompatibleLLM(LLMProvider):
    """Adapter for any OpenAI-compatible /v1/chat/completions endpoint."""

    def __init__(
        self,
        *,
        model: str | None = None,
        base_url: str | None = None,
        api_key_env: str | None = None,
        api_key: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        self._model = model
        self._base_url = base_url
        self._api_key_env = api_key_env
        self._explicit_api_key = api_key
        self._timeout = float(timeout or 60.0)

    def _endpoint_url(self) -> str:
        raw = (self._base_url or "").strip().rstrip("/")
        if not raw:
            raise ProviderError("base_url is required for openai_compatible provider")
        if raw.endswith("/chat/completions"):
            return raw
        return f"{raw}/chat/completions"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        key = self._explicit_api_key if self._explicit_api_key is not None else resolve_env_secret(self._api_key_env)
        if self._api_key_env and not key:
            raise ProviderError(f"{self._api_key_env} not set")
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    async def chat(self, *, messages: list[dict], max_tokens: int = 1024) -> LLMReply:
        model = (self._model or "").strip()
        if not model:
            raise ProviderError("model is required for openai_compatible provider")

        url = self._endpoint_url()
        headers = self._headers()
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": 0.7,
        }

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderError(f"OpenAI-compatible request timed out: {exc}") from exc
        except httpx.RequestError as exc:
            raise ProviderError(f"OpenAI-compatible connection error: {exc}") from exc

        if response.status_code != 200:
            try:
                error = response.json()
                message = error.get("error", {}).get("message", response.text[:200])
            except Exception:
                message = response.text[:200]
            raise ProviderError(f"OpenAI-compatible {response.status_code}: {message}")

        try:
            data = response.json()
            text = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"Unexpected OpenAI-compatible response format: {exc}") from exc

        usage = data.get("usage", {}) or {}
        return LLMReply(
            text=text or "",
            tokens_in=int(usage.get("prompt_tokens", 0) or 0),
            tokens_out=int(usage.get("completion_tokens", 0) or 0),
            model=data.get("model", model),
        )

    async def generate_vision(
        self,
        *,
        prompt: str,
        image_base64: str,
        system_prompt: str | None = None,
        max_tokens: int = 1024,
    ) -> LLMReply:
        clean_base64 = image_base64
        mime_type = "image/jpeg"
        if "," in clean_base64:
            header, clean_base64 = clean_base64.split(",", 1)
            lower_header = header.lower()
            if "png" in lower_header:
                mime_type = "image/png"
            elif "webp" in lower_header:
                mime_type = "image/webp"

        image_url = f"data:{mime_type};base64,{clean_base64.strip()}"
        messages: list[dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": image_url}},
            ],
        })
        return await self.chat(messages=messages, max_tokens=max_tokens)
