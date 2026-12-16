"""Fish Speech / OpenAudio-S1 Text-to-Speech provider (tops open TTS Arena vs ElevenLabs)."""

from __future__ import annotations

import logging

import httpx

from app.config import settings
from app.core.exceptions import ProviderError, ProviderResponseError
from app.core.sanitizer import mask_secrets
from app.providers.llm.openai_compatible import resolve_env_secret

logger = logging.getLogger(__name__)


class FishSpeechTTSProvider:
    """
    Fish Speech / OpenAudio S1 TTS provider.
    Supports:
    1. Self-hosted Fish Speech API server (`FISH_SPEECH_BASE_URL` or `entry.base_url`)
    2. Fish Audio hosted API (`FISH_AUDIO_API_KEY`, free tier credits available)
    """

    CLOUD_URL = "https://api.fish.audio/v1/tts"

    def __init__(
        self,
        *,
        model: str | None = None,
        base_url: str | None = None,
        api_key_env: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.model = (model or "fish-speech-1.5").strip()
        self.base_url = (base_url or getattr(settings, "FISH_SPEECH_BASE_URL", "") or "").strip().rstrip("/")
        self.api_key_env = api_key_env
        self.timeout = float(timeout or 30.0)

    def _resolve_key(self) -> str:
        return resolve_env_secret(self.api_key_env, "FISH_AUDIO_API_KEY")

    async def generate_speech(self, text: str, language: str | None = None) -> bytes:
        clean_text, _ = mask_secrets(text or "")
        clean_text = clean_text.strip()
        if not clean_text:
            raise ProviderResponseError("There is no response text to speak.")

        url = f"{self.base_url}/v1/tts" if self.base_url and not self.base_url.endswith("/v1/tts") else (self.base_url or self.CLOUD_URL)
        key = self._resolve_key()
        if url == self.CLOUD_URL and (not key or key.startswith("your_")):
            raise ProviderError("Fish Speech requires FISH_AUDIO_API_KEY or a local FISH_SPEECH_BASE_URL server.")

        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        if self.model:
            headers["model"] = self.model

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                url,
                headers=headers,
                json={"text": clean_text, "format": "mp3", "normalize": True},
            )
        if resp.status_code != 200 or not resp.content:
            raise ProviderError(f"Fish Speech {resp.status_code}: {resp.text[:200]}")
        return resp.content
