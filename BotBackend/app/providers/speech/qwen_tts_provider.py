"""Qwen3-TTS open-source expressive multilingual Text-to-Speech provider (Apache 2.0)."""

from __future__ import annotations

import asyncio
import io
import logging
import wave
from typing import Any

import httpx
import numpy as np

from app.config import settings
from app.core.exceptions import ProviderError, ProviderResponseError
from app.core.sanitizer import mask_secrets
from app.providers.llm.openai_compatible import resolve_env_secret

logger = logging.getLogger(__name__)

_LOCAL_QWEN_TTS: dict[str, Any] = {}


class Qwen3TTSProvider:
    """
    Expressive Qwen3-TTS provider (outperforms commercial TTS on natural prosody & voice design).
    Supports:
    1. Custom OpenAI-compatible / vLLM-Omni / Gradio local endpoint (`QWEN_TTS_BASE_URL` or `entry.base_url`)
    2. Alibaba DashScope cloud API (`DASHSCOPE_API_KEY`)
    3. Local `qwen_tts` Python runtime (`Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice` / `0.6B`)
    """

    DASHSCOPE_URL = "https://dashscope-intl.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"

    def __init__(
        self,
        *,
        model: str | None = None,
        base_url: str | None = None,
        api_key_env: str | None = None,
        speaker: str = "Vivian",
        timeout: float = 35.0,
    ) -> None:
        self.model = (model or getattr(settings, "QWEN_TTS_MODEL", "") or "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice").strip()
        self.base_url = (base_url or getattr(settings, "QWEN_TTS_BASE_URL", "") or "").strip().rstrip("/")
        self.api_key_env = api_key_env
        self.speaker = speaker
        self.timeout = float(timeout or 35.0)

    def _resolve_dashscope_key(self) -> str:
        return resolve_env_secret(self.api_key_env, "DASHSCOPE_API_KEY")

    async def generate_speech(self, text: str, language: str | None = None) -> bytes:
        clean_text, _ = mask_secrets(text or "")
        clean_text = clean_text.strip()
        if not clean_text:
            raise ProviderResponseError("There is no response text to speak.")

        if self.base_url:
            return await self._synthesize_custom_endpoint(clean_text, language)

        dash_key = self._resolve_dashscope_key()
        if dash_key and not dash_key.startswith("your_"):
            return await self._synthesize_dashscope(clean_text, language, dash_key)

        try:
            import importlib
            importlib.import_module("qwen_tts")
            return await asyncio.to_thread(self._synthesize_local_sync, clean_text, language)
        except ImportError:
            pass

        raise ProviderError(
            "Qwen3-TTS requires QWEN_TTS_BASE_URL (local server), DASHSCOPE_API_KEY, or the 'qwen-tts' package."
        )

    async def _synthesize_custom_endpoint(self, text: str, language: str | None) -> bytes:
        key = self._resolve_dashscope_key()
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        url = self.base_url
        if not url.endswith("/audio/speech"):
            url = f"{url}/audio/speech" if url.endswith("/v1") else f"{url}/v1/audio/speech"

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                url,
                headers=headers,
                json={"model": self.model, "input": text, "voice": self.speaker, "response_format": "wav"},
            )
        if resp.status_code != 200 or not resp.content:
            raise ProviderError(f"Qwen3-TTS endpoint returned {resp.status_code}")
        return resp.content

    async def _synthesize_dashscope(self, text: str, language: str | None, api_key: str) -> bytes:
        payload = {
            "model": self.model if "qwen" in self.model.lower() and "tts" in self.model.lower() else "qwen3-tts-flash",
            "input": {"text": text, "voice": self.speaker, "language_type": "Auto"},
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                self.DASHSCOPE_URL,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=payload,
            )
            if resp.status_code != 200:
                raise ProviderError(f"Qwen3-TTS DashScope {resp.status_code}: {resp.text[:220]}")
            body = resp.json()
            audio_url = ((body.get("output") or {}).get("audio") or {}).get("url")
            if not audio_url:
                raise ProviderResponseError("Qwen3-TTS DashScope returned no audio URL")
            audio_resp = await client.get(audio_url)
            audio_resp.raise_for_status()
            return audio_resp.content

    def _synthesize_local_sync(self, text: str, language: str | None) -> bytes:
        from qwen_tts import Qwen3TTSModel

        model_id = self.model if "/" in self.model else "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice"
        tts = _LOCAL_QWEN_TTS.get(model_id)
        if tts is None:
            tts = Qwen3TTSModel.from_pretrained(model_id, device_map="auto")
            _LOCAL_QWEN_TTS[model_id] = tts

        lang_label = "English" if (language or "").lower() == "en" else "Auto"
        wavs, sr = tts.generate_custom_voice(text=text, language=lang_label, speaker=self.speaker)
        samples = np.asarray(wavs[0])
        pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(int(sr or 24000))
            wf.writeframes(pcm)
        return buf.getvalue()
