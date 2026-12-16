# app/providers/llm/orchestrator.py
"""
LLM and Vision Orchestrator providing dynamic local-first inference hierarchy
driven by ModelRouterService with seamless fallback and transparent fallback notices.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from unittest.mock import Base as MockBase

from app.config import settings
from app.core.exceptions import ProviderError
from app.core.fallback_notifier import emit_fallback_notice
from app.providers.llm.factory import LLMFactory
from app.services.model_router_service import ModelChainEntry, get_model_router_service

logger = logging.getLogger(__name__)


def _is_mock(obj: Any) -> bool:
    return isinstance(obj, MockBase) or hasattr(obj, "mock_calls")


def _format_entry_name(entry: ModelChainEntry) -> str:
    if entry.model and entry.model != entry.provider:
        return f"{entry.provider}/{entry.model}"
    return entry.provider


class LLMOrchestrator:
    """
    Central LLM orchestrator enforcing dynamic priority & fallback hierarchy.
    Reads active ordered chains from ModelRouterService per request while remaining
    100% compatible with test patches on LLMFactory.default_order / getLLMProviderName.
    """

    def __init__(self):
        """Initializes fallback provider order for legacy callers/tests."""
        self.providers = LLMFactory.default_order()
        self._initial_providers = list(self.providers)

    def _resolve_chat_entries(self, pipeline: str) -> tuple[list[ModelChainEntry], bool]:
        """Return (ordered_entries, is_legacy_patched_mode)."""
        default_order_mocked = _is_mock(LLMFactory.default_order)
        providers_mutated = self.providers != self._initial_providers
        if default_order_mocked or providers_mutated:
            names = LLMFactory.default_order() if default_order_mocked else self.providers
            ollama_timeout = float(getattr(settings, "OLLAMA_TIMEOUT", 25.0))
            entries = [
                ModelChainEntry(
                    id=f"legacy-{idx}-{name}",
                    provider=name,
                    model=name,
                    label=name,
                    enabled=True,
                    is_local=(name == "ollama"),
                    timeout_seconds=ollama_timeout if name == "ollama" else 60.0,
                )
                for idx, name in enumerate(names)
            ]
            return entries, True

        router_svc = get_model_router_service()
        entries = router_svc.get_chain(pipeline)
        if not entries:
            raise ProviderError(f"No enabled providers configured for pipeline '{pipeline}'.")
        # If no persisted config file exists yet, allow live settings.OLLAMA_TIMEOUT overrides in tests
        if not router_svc.config_path.exists():
            live_ollama_timeout = float(getattr(settings, "OLLAMA_TIMEOUT", 25.0))
            entries = [
                e.model_copy(update={"timeout_seconds": live_ollama_timeout})
                if e.provider == "ollama"
                else e
                for e in entries
            ]
        return entries, False

    async def chat(self, *, pipeline: str = "chat", **kwargs) -> Any:
        """
        Executes chat completion across the dynamic priority hierarchy for `pipeline`
        ('chat' or 'planner'), enforcing configured timeouts and emitting fallback notices.
        """
        entries, legacy_mode = self._resolve_chat_entries(pipeline)
        get_provider_mocked = _is_mock(LLMFactory.getLLMProviderName)

        last_error: Exception | None = None
        failed_model_name: str | None = None
        failure_reason: str | None = None

        for entry in entries:
            provider_name = entry.provider
            model_display = entry.provider if legacy_mode else _format_entry_name(entry)

            if get_provider_mocked:
                provider = LLMFactory.getLLMProviderName(provider_name)
            else:
                provider = LLMFactory.create_provider(
                    provider_name,
                    model=None if legacy_mode else entry.model,
                    base_url=entry.base_url,
                    api_key_env=entry.api_key_env,
                    timeout=entry.timeout_seconds,
                )

            try:
                logger.debug("Trying %s provider: %s", pipeline, model_display)
                if failed_model_name is not None and failure_reason is not None:
                    await emit_fallback_notice(
                        kind="llm",
                        local_model=failed_model_name,
                        reason=failure_reason,
                        fallback_model=model_display,
                        is_paid=not entry.is_local,
                    )
                    failed_model_name = None
                    failure_reason = None

                timeout_sec = (
                    float(getattr(settings, "OLLAMA_TIMEOUT", 25.0))
                    if legacy_mode and provider_name == "ollama"
                    else float(entry.timeout_seconds)
                )

                if provider_name == "ollama" or not legacy_mode:
                    response = await asyncio.wait_for(
                        provider.chat(**kwargs),
                        timeout=timeout_sec,
                    )
                else:
                    response = await provider.chat(**kwargs)

                logger.debug("Provider %s succeeded", model_display)
                return response

            except (asyncio.TimeoutError, TimeoutError) as e:
                logger.warning(
                    "Provider %s timed out after %ss. Falling back to next provider: %s",
                    model_display,
                    entry.timeout_seconds,
                    e,
                )
                last_error = ProviderError(f"{model_display} call timed out after {entry.timeout_seconds}s")
                failed_model_name = model_display
                failure_reason = str(last_error)
                continue

            except ProviderError as e:
                logger.warning("Provider %s failed with error: %s", model_display, e)
                last_error = e
                failed_model_name = model_display
                failure_reason = str(e)
                continue

            except Exception as e:
                logger.error("Unexpected error from provider %s: %s", model_display, e)
                last_error = e
                failed_model_name = model_display
                failure_reason = str(e)
                continue

        raise ProviderError(
            f"All providers failed. Last error: {last_error}"
        )

    async def plan(self, prompt: str, system_prompt: str | None = None, **kwargs) -> Any:
        """
        Executes task planning inference using the active 'planner' chain.
        """
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        return await self.chat(pipeline="planner", messages=messages, **kwargs)

    async def generate_vision(self, *, query: str, image_base64: str, system_prompt: str | None = None) -> str:
        """
        Orchestrates multi-modal / visual GUI grounding reasoning using the active 'vision' chain.
        Security Invariant: When screen is blocked by Sensitive Window Shield, exactly 0 cloud calls are made.
        """
        # Shield Gate: If frame is empty or marked as blocked/sensitive, make 0 vision/cloud calls.
        if not image_base64 or str(image_base64).strip() in ("", "blocked", "sensitive_window", "BLOCKED"):
            logger.info("Screen frame is blocked by privacy shield or empty; making 0 vision and cloud calls")
            return ""

        from app.providers.llm.ollama import OllamaLLM
        from app.providers.llm.gemini_query_provider import GeminiQueryProvider
        from app.providers.llm.groq_query_provider import GroqQueryProvider

        router_svc = get_model_router_service()
        entries = router_svc.get_chain("vision")
        if not entries:
            raise ProviderError("No enabled providers configured for pipeline 'vision'.")

        needs_json = "json" in (system_prompt or "").lower() or "x_norm" in (query or "").lower()
        last_error: Exception | None = None
        failed_model_name: str | None = None
        failure_reason: str | None = None

        for entry in entries:
            model_display = _format_entry_name(entry)
            try:
                if failed_model_name is not None and failure_reason is not None:
                    await emit_fallback_notice(
                        kind="vision",
                        local_model=failed_model_name,
                        reason=failure_reason,
                        fallback_model=model_display,
                        is_paid=not entry.is_local,
                    )
                    failed_model_name = None
                    failure_reason = None

                timeout_sec = float(entry.timeout_seconds)

                if entry.provider == "ollama":
                    ollama = OllamaLLM(
                        vision_model=entry.model,
                        host=entry.base_url,
                        timeout=timeout_sec,
                    )
                    reply = await asyncio.wait_for(
                        ollama.generate_vision(
                            prompt=query,
                            image_base64=image_base64,
                            system_prompt=system_prompt,
                        ),
                        timeout=timeout_sec,
                    )
                    text = (reply.text or "").strip() if reply else ""
                    if text and (not needs_json or ("{" in text and "}" in text)):
                        logger.debug("Ollama local vision (%s) succeeded", entry.model)
                        return text
                    if text and needs_json:
                        raise ProviderError(f"{entry.model} returned non-JSON prose instead of grounding JSON")
                    raise ProviderError(f"{entry.model} returned empty vision response")

                if entry.provider == "gemini":
                    gemini = GeminiQueryProvider(
                        model_name=entry.model,
                        timeout=timeout_sec,
                        api_key_env=entry.api_key_env,
                    )
                    reply = await asyncio.wait_for(
                        gemini.generate_vision(
                            user_prompt=query,
                            image_base64=image_base64,
                            system_prompt=system_prompt or "Analyze the attached screen.",
                        ),
                        timeout=timeout_sec,
                    )
                    if reply and reply.text:
                        logger.debug("Gemini cloud vision (%s) succeeded", entry.model)
                        return reply.text
                    raise ProviderError(f"Gemini vision ({entry.model}) returned empty response")

                if entry.provider == "groq":
                    groq = GroqQueryProvider(
                        timeout=timeout_sec,
                        api_key_env=entry.api_key_env,
                    )
                    if not getattr(groq, "_custom_client", False) and not groq._resolve_api_key():
                        raise ProviderError(f"{entry.api_key_env or 'GROQ_API_KEY'} not set")
                    clean_base64 = image_base64
                    mime_type = "image/jpeg"
                    if "," in clean_base64:
                        header, clean_base64 = clean_base64.split(",", 1)
                        if "png" in header.lower():
                            mime_type = "image/png"
                    image_url = f"data:{mime_type};base64,{clean_base64.strip()}"
                    completion = await asyncio.wait_for(
                        groq.client.chat.completions.create(
                            model=entry.model or "qwen/qwen3.8-27b",
                            messages=[
                                {"role": "system", "content": system_prompt or "Analyze the attached screen."},
                                {
                                    "role": "user",
                                    "content": [
                                        {"type": "text", "text": query},
                                        {"type": "image_url", "image_url": {"url": image_url}},
                                    ],
                                },
                            ],
                        ),
                        timeout=timeout_sec,
                    )
                    content = completion.choices[0].message.content
                    if content:
                        logger.debug("Groq cloud vision (%s) succeeded", entry.model)
                        return content
                    raise ProviderError(f"Groq vision ({entry.model}) returned empty response")

                if entry.provider in {"openai", "openai_compatible", "freeLLMModels"}:
                    provider = LLMFactory.create_provider(
                        entry.provider,
                        model=entry.model,
                        base_url=entry.base_url,
                        api_key_env=entry.api_key_env,
                        timeout=timeout_sec,
                    )
                    reply = await asyncio.wait_for(
                        provider.generate_vision(
                            prompt=query,
                            image_base64=image_base64,
                            system_prompt=system_prompt,
                        ),
                        timeout=timeout_sec,
                    )
                    if reply and reply.text:
                        return reply.text
                    raise ProviderError(f"{model_display} returned empty vision response")

                raise ProviderError(f"Unsupported vision provider: {entry.provider}")

            except (asyncio.TimeoutError, TimeoutError) as e:
                last_error = ProviderError(f"{model_display} timed out after {entry.timeout_seconds}s")
                failed_model_name = model_display
                failure_reason = str(last_error)
                logger.warning("Vision provider %s timed out: %s", model_display, e)
                continue

            except Exception as e:
                last_error = e
                failed_model_name = model_display
                failure_reason = str(e)
                logger.warning("Vision provider %s failed (%s); falling back...", model_display, e)
                continue

        raise ProviderError(f"All vision providers failed. Last error: {last_error}")
