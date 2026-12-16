from __future__ import annotations

import logging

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

DEEPGRAM_LISTEN_URL = "https://api.deepgram.com/v1/listen"


class DeepgramSTTProvider:
    """
    Wraps Deepgram's pre-recorded /listen endpoint. Uses Nova-3 with
    language=multi for Hindi+English code-switching — Nova-3 does NOT
    support this via a fixed language code (language=hi or language=en);
    multilingual codeswitching is a distinct mode
    (https://developers.deepgram.com/docs/multilingual-code-switching).
    """

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
    ):
        self.api_key = api_key or settings.DEEPGRAM_API_KEY
        self.model = model or settings.DEEPGRAM_MODEL
        self.timeout = timeout or settings.DEEPGRAM_TIMEOUT_SECONDS

    async def transcribe(self, audio_bytes: bytes, content_type: str) -> dict:
        """
        audio_bytes: raw audio file bytes (webm/wav/mp3/m4a/ogg — whatever
        the client's mic recorder produced)
        content_type: the audio's actual MIME type (e.g. "audio/webm"),
        passed through as-is to Deepgram so it knows how to decode it.
        Returns: {"transcript": str, "confidence": float}
        """
        if not self.api_key:
            logger.error("DEEPGRAM_API_KEY is not configured.")
            raise ProviderAuthenticationError(
                "Voice transcription is currently unavailable. Please try again later."
            )

        params = {
            "model": self.model,
            "language": "multi",
            "smart_format": "true",
            "punctuate": "true",
        }

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(
                    DEEPGRAM_LISTEN_URL,
                    params=params,
                    content=audio_bytes,
                    headers={
                        "Authorization": f"Token {self.api_key}",
                        "Content-Type": content_type,
                    },
                )
                resp.raise_for_status()
                body = resp.json()

        except httpx.TimeoutException as e:
            logger.error("Deepgram request timed out: %s", e)

            raise ProviderTimeoutError(
                "Transcription is taking longer than expected. Please try again."
            ) from e

        except httpx.HTTPStatusError as e:
            logger.error(
                "Deepgram returned %s: %s",
                e.response.status_code,
                e.response.text,
            )

            if e.response.status_code in (401, 403):
                raise ProviderAuthenticationError(
                    "Voice transcription authentication failed. Please try again later."
                ) from e

            if e.response.status_code == 429:
                raise ProviderRateLimitError(
                    "Too many transcription requests. Please try again later."
                ) from e

            raise ProviderError(
                "We couldn't transcribe your audio right now. Please try again."
            ) from e

        except httpx.RequestError as e:
            logger.error("Deepgram request failed: %s", e)

            raise ProviderConnectionError(
                "We're having trouble connecting to the transcription service. Please try again."
            ) from e

        try:
            channel = body["results"]["channels"][0]
            alternative = channel["alternatives"][0]
            transcript = alternative.get("transcript", "")
            confidence = alternative.get("confidence", 0.0)

        except (KeyError, IndexError) as e:
            logger.error(
                "Unexpected Deepgram response shape: %s | body=%s",
                e,
                body,
            )

            raise ProviderResponseError(
                "We couldn't understand the transcription service response. Please try again."
            ) from e

        if not transcript.strip():
            logger.warning("Deepgram returned an empty transcript.")

            raise NoSpeechDetectedError(
                "We couldn't detect any speech in that recording. Please try again."
            )

        return {
            "transcript": transcript,
            "confidence": confidence,
        }


DEEPGRAM_SPEAK_URL = "https://api.deepgram.com/v1/speak"


class DeepgramTTSProvider:
    """Wraps Deepgram's Aura /speak endpoint for low-latency cloud TTS."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
    ) -> None:
        self.api_key = api_key or getattr(settings, "DEEPGRAM_API_KEY", "")
        self.model = model or getattr(settings, "DEEPGRAM_TTS_MODEL", "aura-2-thalia-en")
        self.timeout = float(timeout or getattr(settings, "DEEPGRAM_TIMEOUT_SECONDS", 30.0))

    async def generate_speech(self, text: str, language: str | None = None) -> bytes:
        clean = (text or "").strip()
        if not clean:
            return b""
        if not self.api_key or str(self.api_key).startswith("your_"):
            raise ProviderAuthenticationError("DEEPGRAM_API_KEY is not configured.")
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(
                    DEEPGRAM_SPEAK_URL,
                    params={"model": self.model},
                    headers={
                        "Authorization": f"Token {self.api_key}",
                        "Content-Type": "application/json",
                        "Accept": "audio/mpeg",
                    },
                    json={"text": clean},
                )
                resp.raise_for_status()
                if not resp.content:
                    raise ProviderResponseError("Deepgram TTS returned empty audio.")
                return resp.content
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError("Deepgram TTS timed out.") from exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (401, 403):
                raise ProviderAuthenticationError("Deepgram authentication failed.") from exc
            if exc.response.status_code == 429:
                raise ProviderRateLimitError("Deepgram TTS rate limit exceeded.") from exc
            raise ProviderError(f"Deepgram TTS HTTP {exc.response.status_code}") from exc
        except httpx.RequestError as exc:
            raise ProviderConnectionError(f"Deepgram TTS connection failed: {exc}") from exc