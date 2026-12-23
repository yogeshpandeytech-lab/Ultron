"""Gemini native multimodal STT & prebuilt-voice TTS provider (Gemini-like voice quality)."""

from __future__ import annotations

import base64
import io
import json
import logging
import re
import wave
from typing import Any

import httpx

from app.config import settings
from app.core.exceptions import NoSpeechDetectedError, ProviderError, ProviderResponseError
from app.core.sanitizer import mask_secrets
from app.providers.llm.openai_compatible import resolve_env_secret

logger = logging.getLogger(__name__)


def _wrap_pcm_as_wav(pcm_bytes: bytes, sample_rate: int = 24000, channels: int = 1, sample_width: int = 2) -> bytes:
    """Wrap raw linear PCM audio returned by Gemini TTS into a valid RIFF WAV container."""
    if pcm_bytes.startswith(b"RIFF") and b"WAVE" in pcm_bytes[:16]:
        return pcm_bytes
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sample_width)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


class GeminiVoiceProvider:
    """Multilingual Gemini Speech-to-Text and expressive Gemini TTS over REST v1beta."""

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_key_env: str | None = None,
        stt_model: str | None = None,
        tts_model: str | None = None,
        voice_name: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._explicit_api_key = api_key
        self._api_key_env = api_key_env
        self.stt_model = (stt_model or getattr(settings, "GEMINI_MODEL", "") or "gemini-2.5-flash").strip()
        self.tts_model = (tts_model or getattr(settings, "GEMINI_TTS_MODEL", "") or "gemini-2.5-flash-preview-tts").strip()
        self.voice_name = (voice_name or getattr(settings, "GEMINI_TTS_VOICE", "") or "Charon").strip()
        self.timeout = float(timeout or 30.0)

    def _resolve_key(self) -> str:
        if self._explicit_api_key:
            return self._explicit_api_key
        key = resolve_env_secret(self._api_key_env, "GEMINI_API_KEY")
        if not key or key.startswith("your_"):
            raise ProviderError(f"{self._api_key_env or 'GEMINI_API_KEY'} not set")
        return key

    async def transcribe(self, audio_bytes: bytes, content_type: str = "audio/webm") -> dict[str, Any]:
        if not audio_bytes:
            raise NoSpeechDetectedError("No audio was received.")
        api_key = self._resolve_key()
        b64 = base64.b64encode(audio_bytes).decode("ascii")
        url = f"{self.BASE_URL}/models/{self.stt_model}:generateContent?key={api_key}"
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {
                            "text": (
                                "Transcribe the user's speech accurately verbatim in its original language "
                                "(supports Hindi, Hinglish, English, and all global languages). "
                                "If there is no speech, return an empty transcript. "
                                'Return ONLY JSON: {"language": "<iso-code>", "transcript": "<verbatim text>"}'
                            )
                        },
                        {
                            "inlineData": {
                                "mimeType": content_type.split(";", 1)[0].strip() or "audio/webm",
                                "data": b64,
                            }
                        },
                    ],
                }
            ],
            "generationConfig": {"temperature": 0.0, "maxOutputTokens": 512},
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, json=payload)
        if resp.status_code != 200:
            raise ProviderError(f"Gemini STT {resp.status_code}: {resp.text[:220]}")
        body = resp.json()
        try:
            raw = str(body["candidates"][0]["content"]["parts"][0]["text"] or "").strip()
        except Exception as exc:
            raise ProviderResponseError(f"Unexpected Gemini STT payload: {exc}") from exc

        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE | re.DOTALL).strip()
        lang = "auto"
        transcript = cleaned
        if cleaned.startswith("{"):
            try:
                parsed = json.loads(cleaned)
                transcript = str(parsed.get("transcript") or "").strip()
                lang = str(parsed.get("language") or "auto").strip()
            except json.JSONDecodeError:
                pass
        if not transcript:
            raise NoSpeechDetectedError("No clear speech detected.")
        return {"transcript": transcript, "language": lang, "confidence": 0.96}

    async def generate_speech(self, text: str, language: str | None = None) -> bytes:
        clean_text, _ = mask_secrets(text or "")
        clean_text = clean_text.strip()
        if not clean_text:
            raise ProviderResponseError("There is no response text to speak.")

        api_key = self._resolve_key()
        url = f"{self.BASE_URL}/models/{self.tts_model}:generateContent?key={api_key}"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": clean_text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {
                            "voiceName": self.voice_name,
                        }
                    }
                },
            },
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, json=payload)
        if resp.status_code != 200:
            raise ProviderError(f"Gemini TTS {resp.status_code}: {resp.text[:220]}")
        body = resp.json()
        try:
            parts = body["candidates"][0]["content"]["parts"]
            inline = next((p["inlineData"] for p in parts if isinstance(p, dict) and p.get("inlineData")), None)
            if not inline or not inline.get("data"):
                raise ValueError("Missing inlineData audio in Gemini TTS response")
            raw_audio = base64.b64decode(inline["data"])
            mime = str(inline.get("mimeType") or "").lower()
        except Exception as exc:
            raise ProviderResponseError(f"Unexpected Gemini TTS response: {exc}") from exc

        if "pcm" in mime or "l16" in mime or not raw_audio.startswith(b"RIFF"):
            rate = 24000
            m = re.search(r"rate=(\d+)", mime)
            if m:
                rate = int(m.group(1))
            return _wrap_pcm_as_wav(raw_audio, sample_rate=rate)
        return raw_audio
