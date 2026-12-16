"""
Dynamic Text-to-Speech wrapper reading the active 'tts' priority chain from
ModelRouterService (default: Kokoro-82M local -> Edge-TTS cloud) with transparent fallback notice.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator
from typing import Any

from app.config import settings
from app.core.exceptions import ProviderError, ProviderResponseError
from app.core.fallback_notifier import emit_fallback_notice
from app.providers.llm.openai_compatible import resolve_env_secret
from app.services.model_router_service import ModelChainEntry, get_model_router_service

logger = logging.getLogger(__name__)

_UNSET = object()

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+|\n+")


def chunk_text_for_tts(text: str, max_chars: int = 180) -> list[str]:
    """
    Splits multi-sentence text into low-latency TTS chunks of at most `max_chars`,
    preferring sentence boundaries (., !, ?, ।, newlines) and falling back to
    clause/word boundaries for very long sentences.
    """
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []
    limit = max(20, int(max_chars))

    raw_sentences = [
        part.strip()
        for part in _SENTENCE_SPLIT_RE.split((text or "").strip())
        if part and part.strip()
    ]
    if not raw_sentences:
        return []

    chunks: list[str] = []

    def _split_long_sentence(sentence: str) -> list[str]:
        if len(sentence) <= limit:
            return [sentence]
        sub_parts: list[str] = []
        remaining = sentence
        while len(remaining) > limit:
            window = remaining[:limit]
            # Prefer clause punctuation, then space
            split_idx = max(window.rfind("; "), window.rfind(", "), window.rfind(" "))
            if split_idx <= 0:
                split_idx = limit
            else:
                if window[split_idx] in {",", ";"}:
                    split_idx += 1
            head = remaining[:split_idx].strip()
            if head:
                sub_parts.append(head)
            remaining = remaining[split_idx:].strip()
        if remaining:
            sub_parts.append(remaining)
        return sub_parts

    current = ""
    for sentence in raw_sentences:
        sentence = re.sub(r"\s+", " ", sentence).strip()
        if not sentence:
            continue
        if len(sentence) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.extend(_split_long_sentence(sentence))
            continue

        candidate = f"{current} {sentence}".strip() if current else sentence
        if len(candidate) <= limit:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = sentence

    if current:
        chunks.append(current)

    return chunks


def _format_entry_name(entry: ModelChainEntry) -> str:
    if entry.model and entry.model != entry.provider:
        return f"{entry.provider}/{entry.model}"
    return entry.provider


class LocalFirstTTSProvider:
    """Enforces dynamic TTS priority chain (Kokoro <-> Edge-TTS) with transparent fallback notice."""

    def __init__(self, local_provider: Any = _UNSET, fallback_provider: Any = _UNSET) -> None:
        self._fallback_explicit_none = fallback_provider is None
        if local_provider is _UNSET:
            from app.providers.speech.tts_kokoro_provider import KokoroTTSProvider
            self.local_provider = KokoroTTSProvider()
        else:
            self.local_provider = local_provider

        if fallback_provider is _UNSET:
            from app.providers.speech.tts_edge_provider import EdgeTTSProvider
            self.fallback_provider = EdgeTTSProvider()
        else:
            self.fallback_provider = fallback_provider

    async def generate_speech(self, text: str, language: str | None = None) -> bytes:
        entries = get_model_router_service().get_chain("tts")
        if not entries:
            raise ProviderResponseError("No enabled TTS providers configured.")

        last_error: Exception | None = None
        failed_model_name: str | None = None
        failure_reason: str | None = None

        for entry in entries:
            if entry.provider == "edge_tts" and self._fallback_explicit_none:
                continue

            model_display = _format_entry_name(entry)
            if entry.provider not in {"supertonic", "kokoro", "edge_tts", "elevenlabs", "deepgram", "gemini", "qwen3_tts", "fish_speech"}:
                continue

            try:
                if failed_model_name is not None and failure_reason is not None:
                    await emit_fallback_notice(
                        kind="tts",
                        local_model=failed_model_name,
                        reason=failure_reason,
                        fallback_model=model_display,
                        is_paid=(not entry.is_local and entry.provider != "edge_tts"),
                    )
                    failed_model_name = None
                    failure_reason = None

                if entry.provider == "supertonic":
                    from app.providers.speech.supertonic_tts_provider import SupertonicTTSProvider

                    st = SupertonicTTSProvider(model=entry.model or "supertonic-3")
                    return await asyncio.wait_for(
                        st.generate_speech(text, language),
                        timeout=float(entry.timeout_seconds),
                    )

                if entry.provider == "elevenlabs":
                    api_key = resolve_env_secret(entry.api_key_env, "ELEVENLABS_API_KEY")
                    if not api_key or api_key.startswith("your_"):
                        raise ProviderError(f"{entry.api_key_env or 'ELEVENLABS_API_KEY'} not set")
                    from app.providers.speech.elevenlabs_provider import ElevenLabsProvider

                    el = ElevenLabsProvider(
                        api_key=api_key,
                        tts_model=entry.model or getattr(settings, "ELEVENLABS_TTS_MODEL", "eleven_multilingual_v2"),
                        timeout=float(entry.timeout_seconds),
                    )
                    return await asyncio.wait_for(
                        el.generate_speech(text, language),
                        timeout=float(entry.timeout_seconds),
                    )

                if entry.provider == "deepgram":
                    api_key = resolve_env_secret(entry.api_key_env, "DEEPGRAM_API_KEY")
                    if not api_key or api_key.startswith("your_"):
                        raise ProviderError(f"{entry.api_key_env or 'DEEPGRAM_API_KEY'} not set")
                    from app.providers.speech.deepgram_provider import DeepgramTTSProvider

                    dg_tts = DeepgramTTSProvider(
                        api_key=api_key,
                        model=entry.model or getattr(settings, "DEEPGRAM_TTS_MODEL", "aura-2-thalia-en"),
                        timeout=float(entry.timeout_seconds),
                    )
                    return await asyncio.wait_for(
                        dg_tts.generate_speech(text, language),
                        timeout=float(entry.timeout_seconds),
                    )

                if entry.provider == "qwen3_tts":
                    from app.providers.speech.qwen_tts_provider import Qwen3TTSProvider

                    qt = Qwen3TTSProvider(
                        model=entry.model,
                        base_url=entry.base_url,
                        api_key_env=entry.api_key_env,
                        timeout=float(entry.timeout_seconds),
                    )
                    return await asyncio.wait_for(
                        qt.generate_speech(text, language),
                        timeout=float(entry.timeout_seconds),
                    )

                if entry.provider == "fish_speech":
                    from app.providers.speech.fish_speech_provider import FishSpeechTTSProvider

                    fs = FishSpeechTTSProvider(
                        model=entry.model,
                        base_url=entry.base_url,
                        api_key_env=entry.api_key_env,
                        timeout=float(entry.timeout_seconds),
                    )
                    return await asyncio.wait_for(
                        fs.generate_speech(text, language),
                        timeout=float(entry.timeout_seconds),
                    )

                if entry.provider == "gemini":
                    from app.providers.speech.gemini_voice_provider import GeminiVoiceProvider

                    gv = GeminiVoiceProvider(
                        api_key_env=entry.api_key_env,
                        tts_model=entry.model or getattr(settings, "GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts"),
                        timeout=float(entry.timeout_seconds),
                    )
                    return await asyncio.wait_for(
                        gv.generate_speech(text, language),
                        timeout=float(entry.timeout_seconds),
                    )

                provider = self.local_provider if entry.provider == "kokoro" else self.fallback_provider
                if provider is None:
                    continue

                return await asyncio.wait_for(
                    provider.generate_speech(text, language),
                    timeout=float(entry.timeout_seconds),
                )
            except (asyncio.TimeoutError, TimeoutError):
                reason = f"timed out after {float(entry.timeout_seconds)}s"
                last_error = ProviderError(reason)
                failed_model_name = model_display
                failure_reason = reason
                logger.warning("TTS provider %s %s; attempting next in chain...", model_display, reason)
                continue
            except Exception as exc:
                last_error = exc
                failed_model_name = model_display
                failure_reason = str(exc) or type(exc).__name__
                logger.warning("TTS provider %s failed (%s); attempting next in chain...", model_display, failure_reason)
                continue

        raise ProviderResponseError(f"TTS failed: {last_error}") from last_error

    async def synthesize_streaming_chunks(
        self,
        text: str,
        language: str | None = None,
        *,
        max_chars: int = 180,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yields sentence-chunked TTS audio payloads for low-latency streaming playback."""
        chunks = chunk_text_for_tts(text, max_chars=max_chars)
        total = len(chunks)
        for idx, chunk in enumerate(chunks):
            audio = await self.generate_speech(chunk, language=language)
            yield {
                "index": idx,
                "total": total,
                "text": chunk,
                "audio": audio,
            }


async def synthesize_streaming_chunks(
    text: str,
    language: str | None = None,
    *,
    provider: LocalFirstTTSProvider | None = None,
    max_chars: int = 180,
) -> AsyncIterator[dict[str, Any]]:
    """Module-level helper for sentence-by-sentence streaming TTS synthesis."""
    tts = provider or LocalFirstTTSProvider()
    async for item in tts.synthesize_streaming_chunks(text, language=language, max_chars=max_chars):
        yield item
