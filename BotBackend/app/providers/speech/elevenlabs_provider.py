"""ElevenLabs Cloud Speech-to-Text (Scribe) and Text-to-Speech provider."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.config import settings
from app.core.exceptions import (
    NoSpeechDetectedError,
    ProviderAuthenticationError,
    ProviderConnectionError,
    ProviderError,
    ProviderRateLimitError,
    ProviderResponseError,
    ProviderTimeoutError,
)

logger = logging.getLogger(__name__)

ELEVENLABS_TTS_URL = "https://api.elevenlabs.io/v1/text-to-speech"
ELEVENLABS_STT_URL = "https://api.elevenlabs.io/v1/speech-to-text"
ELEVENLABS_MODELS_URL = "https://api.elevenlabs.io/v1/models"
ELEVENLABS_VOICES_URL = "https://api.elevenlabs.io/v1/voices"


class ElevenLabsProvider:
    """Async ElevenLabs STT (Scribe) and TTS (Multilingual/Flash/Turbo) client."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        tts_model: str | None = None,
        stt_model: str | None = None,
        voice_id: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.api_key = api_key or getattr(settings, "ELEVENLABS_API_KEY", "") or ""
        self.tts_model = tts_model or getattr(settings, "ELEVENLABS_TTS_MODEL", "eleven_multilingual_v2")
        self.stt_model = stt_model or getattr(settings, "ELEVENLABS_STT_MODEL", "scribe_v1")
        self.voice_id = voice_id or getattr(settings, "ELEVENLABS_VOICE_ID", "21m00Tcm4TlvDq8ikWAM")
        self.timeout = float(timeout or 30.0)

    def _require_key(self) -> str:
        key = (self.api_key or "").strip()
        if not key or key.startswith("your_"):
            raise ProviderAuthenticationError("ELEVENLABS_API_KEY is not configured.")
        return key

    async def transcribe(self, audio_bytes: bytes, filename: str = "audio.wav") -> dict[str, Any]:
        key = self._require_key()
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(
                    ELEVENLABS_STT_URL,
                    headers={"xi-api-key": key},
                    data={"model_id": self.stt_model},
                    files={"file": (filename or "audio.wav", audio_bytes, "application/octet-stream")},
                )
                resp.raise_for_status()
                body = resp.json()
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError("ElevenLabs STT timed out.") from exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (401, 403):
                raise ProviderAuthenticationError("ElevenLabs API authentication failed.") from exc
            if exc.response.status_code == 429:
                raise ProviderRateLimitError("ElevenLabs rate limit exceeded.") from exc
            raise ProviderError(f"ElevenLabs STT HTTP {exc.response.status_code}") from exc
        except httpx.RequestError as exc:
            raise ProviderConnectionError(f"ElevenLabs STT connection failed: {exc}") from exc

        transcript = str(body.get("text") or "").strip()
        if not transcript:
            raise NoSpeechDetectedError("No speech detected in audio.")
        return {
            "transcript": transcript,
            "language": str(body.get("language_code") or "en"),
        }

    async def generate_speech(self, text: str, language: str | None = None) -> bytes:
        key = self._require_key()
        clean = (text or "").strip()
        if not clean:
            return b""
        payload = {
            "text": clean,
            "model_id": self.tts_model,
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(
                    f"{ELEVENLABS_TTS_URL}/{self.voice_id}",
                    headers={
                        "xi-api-key": key,
                        "Content-Type": "application/json",
                        "Accept": "audio/mpeg",
                    },
                    json=payload,
                )
                resp.raise_for_status()
                if not resp.content:
                    raise ProviderResponseError("ElevenLabs returned empty audio.")
                return resp.content
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError("ElevenLabs TTS timed out.") from exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (401, 403):
                raise ProviderAuthenticationError("ElevenLabs API authentication failed.") from exc
            if exc.response.status_code == 429:
                raise ProviderRateLimitError("ElevenLabs TTS rate limit exceeded.") from exc
            raise ProviderError(f"ElevenLabs TTS HTTP {exc.response.status_code}") from exc
        except httpx.RequestError as exc:
            raise ProviderConnectionError(f"ElevenLabs TTS connection failed: {exc}") from exc
