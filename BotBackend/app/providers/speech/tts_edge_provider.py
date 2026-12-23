from __future__ import annotations

import asyncio
import io
import logging
import re
from typing import Any

from app.core.exceptions import ProviderResponseError
from app.core.sanitizer import mask_secrets

logger = logging.getLogger(__name__)


class EdgeTTSProvider:
    """
    Ultra-Fast, Low-Latency Neural Text-to-Speech Provider using Edge-TTS.
    Provides natural human-like voice synthesis with ~150-250ms latency.
    Supports automatic Hindi / English voice switching:
    - English: 'en-US-JennyNeural' or 'en-US-GuyNeural'
    - Hindi: 'hi-IN-SwaraNeural' or 'hi-IN-MadhurNeural'
    """

    ENGLISH_VOICE = "en-US-GuyNeural"  # ULTRON speaks with a male voice (owner's choice)
    HINDI_VOICE = "hi-IN-MadhurNeural"
    HINGLISH_VOICE = "en-IN-PrabhatNeural"

    def __init__(self, fallback_provider: Any = None, voice: str | None = None) -> None:
        self.fallback_provider = fallback_provider
        self._explicit_voice = voice

    async def generate_speech(self, text: str, language: str | None = None, voice: str | None = None) -> bytes:
        if not text or not text.strip():
            raise ProviderResponseError("There is no response text to speak.")

        # Clean markdown characters, emojis, code blocks before synthesizing
        clean_text = self._clean_for_speech(text)
        if not clean_text:
            clean_text = text.strip()
        clean_text, _ = mask_secrets(clean_text)

        norm_lang = (language or "").strip().lower()
        is_hindi = norm_lang == "hi" or bool(re.search(r"[\u0900-\u097f]", clean_text))
        is_hinglish = norm_lang == "hinglish" or bool(
            re.search(r"\b(bhai|boss|kya|hai|nahi|karo|theek|acha|bolo|batao|samjha)\b", clean_text.lower())
        )
        selected_voice = voice or self._explicit_voice or (
            self.HINDI_VOICE if is_hindi else (self.HINGLISH_VOICE if is_hinglish else self.ENGLISH_VOICE)
        )
        voice = selected_voice

        try:
            import edge_tts

            communicate = edge_tts.Communicate(clean_text, voice=voice)
            audio_buffer = bytearray()
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio_buffer.extend(chunk["data"])

            if not audio_buffer:
                raise ProviderResponseError("Edge-TTS generated empty audio.")

            return bytes(audio_buffer)

        except Exception as exc:
            logger.warning(f"Edge-TTS synthesis error: {exc}. Attempting fallback...")
            if self.fallback_provider:
                try:
                    return await self.fallback_provider.generate_speech(text, language)
                except Exception as fallback_exc:
                    logger.error(f"Fallback TTS failed: {fallback_exc}")
            raise ProviderResponseError(f"Speech synthesis failed: {exc}") from exc

    def _clean_for_speech(self, text: str) -> str:
        # Remove code blocks
        t = re.sub(r"```[\s\S]*?```", " Code snippet omitted for voice. ", text)
        # Remove inline code
        t = re.sub(r"`([^`]+)`", r"\1", t)
        # Remove markdown URLs [text](url) -> text
        t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
        # Remove raw URLs
        t = re.sub(r"https?://\S+", "", t)
        # Remove asterisks, hashtags, underscores
        t = re.sub(r"[*#_~`]", "", t)
        # Collapse whitespace
        t = re.sub(r"\s+", " ", t).strip()
        return t

