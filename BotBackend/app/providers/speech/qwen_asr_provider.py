"""Qwen3-ASR multilingual Speech-to-Text provider (52 languages & dialects)."""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

import httpx

from app.config import settings
from app.core.exceptions import NoSpeechDetectedError, ProviderError, ProviderResponseError
from app.providers.llm.openai_compatible import resolve_env_secret

logger = logging.getLogger(__name__)

_MIME_BY_EXT = {
    ".wav": "audio/wav",
    ".webm": "audio/webm",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
}

_EXT_TO_AUDIO_FORMAT = {
    ".wav": "wav",
    ".webm": "webm",
    ".mp3": "mp3",
    ".ogg": "ogg",
    ".m4a": "mp4",
    ".mp4": "mp4",
}

_LOCAL_QWEN_CACHE: dict[str, Any] = {}


class Qwen3ASRProvider:
    """Multilingual Qwen3-ASR provider supporting DashScope, HF Router, custom OpenAI/vLLM URL, or local qwen-asr."""

    DASHSCOPE_COMPAT_URL = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions"
    HF_ROUTER_BASE = "https://router.huggingface.co/hf-inference/models"

    def __init__(
        self,
        *,
        model: str | None = None,
        base_url: str | None = None,
        api_key_env: str | None = None,
        api_key: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.model = (model or getattr(settings, "QWEN_ASR_MODEL", "") or "Qwen/Qwen3-ASR-1.7B").strip()
        self.base_url = (base_url or getattr(settings, "QWEN_ASR_BASE_URL", "") or "").strip().rstrip("/")
        self.api_key_env = api_key_env
        self._explicit_api_key = api_key
        self.timeout = float(timeout or 30.0)

    def _resolve_dashscope_key(self) -> str:
        if self._explicit_api_key:
            return self._explicit_api_key
        if self.api_key_env and "DASHSCOPE" in self.api_key_env.upper():
            return resolve_env_secret(self.api_key_env, "DASHSCOPE_API_KEY")
        return resolve_env_secret(None, "DASHSCOPE_API_KEY")

    def _resolve_hf_key(self) -> str:
        if self._explicit_api_key:
            return self._explicit_api_key
        if self.api_key_env and "HF" in self.api_key_env.upper():
            return resolve_env_secret(self.api_key_env, "HF_TOKEN")
        return resolve_env_secret(None, "HF_TOKEN")

    def _resolve_custom_key(self) -> str:
        if self._explicit_api_key:
            return self._explicit_api_key
        if self.api_key_env:
            return resolve_env_secret(self.api_key_env, None)
        return resolve_env_secret(None, "DASHSCOPE_API_KEY") or resolve_env_secret(None, "HF_TOKEN")

    async def transcribe(self, audio_bytes: bytes, filename: str = "audio.webm") -> dict[str, Any]:
        if not audio_bytes:
            raise NoSpeechDetectedError("No audio was received.")

        ext = Path(filename).suffix.lower() or ".webm"
        mime_type = _MIME_BY_EXT.get(ext, "audio/webm")
        fmt = _EXT_TO_AUDIO_FORMAT.get(ext, "webm")

        # 1. Explicit OpenAI-compatible / vLLM Qwen3-ASR server URL
        if self.base_url:
            return await self._transcribe_custom_endpoint(audio_bytes, filename, mime_type)

        # 2. Alibaba DashScope cloud API (qwen3-asr-flash / qwen3-asr)
        dashscope_key = self._resolve_dashscope_key()
        if dashscope_key and not dashscope_key.startswith("your_"):
            return await self._transcribe_dashscope(audio_bytes, mime_type, fmt, dashscope_key)

        # 3. HuggingFace Inference Router for open Qwen/Qwen3-ASR-1.7B / 0.6B
        hf_key = self._resolve_hf_key()
        if hf_key and not hf_key.startswith("your_"):
            return await self._transcribe_hf_router(audio_bytes, mime_type, hf_key)

        # 4. Local qwen-asr Python runtime if installed
        try:
            import importlib
            importlib.import_module("qwen_asr")
            return await asyncio.to_thread(self._transcribe_local_sync, audio_bytes, ext)
        except ImportError:
            pass

        raise ProviderError(
            "Qwen3-ASR requires DASHSCOPE_API_KEY, HF_TOKEN, QWEN_ASR_BASE_URL, or the local 'qwen-asr' package."
        )

    async def _transcribe_custom_endpoint(
        self, audio_bytes: bytes, filename: str, mime_type: str
    ) -> dict[str, Any]:
        key = self._resolve_custom_key()
        headers: dict[str, str] = {}
        if key:
            headers["Authorization"] = f"Bearer {key}"

        url = self.base_url
        if not url.endswith("/audio/transcriptions"):
            url = f"{url}/audio/transcriptions" if url.endswith("/v1") else f"{url}/v1/audio/transcriptions"

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                url,
                headers=headers,
                data={"model": self.model},
                files={"file": (filename, audio_bytes, mime_type)},
            )
        if resp.status_code != 200:
            raise ProviderError(f"Qwen3-ASR server returned {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        transcript = str(data.get("text") or data.get("transcript") or "").strip()
        if not transcript:
            raise NoSpeechDetectedError("No clear speech detected.")
        return {"transcript": transcript, "language": str(data.get("language") or "auto"), "confidence": 0.94}

    async def _transcribe_dashscope(
        self, audio_bytes: bytes, mime_type: str, fmt: str, api_key: str
    ) -> dict[str, Any]:
        b64_audio = base64.b64encode(audio_bytes).decode("ascii")
        model_name = self.model if "dashscope" in self.model or "flash" in self.model else "qwen3-asr-flash"
        payload = {
            "model": model_name,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_audio",
                            "input_audio": {
                                "data": f"data:{mime_type};base64,{b64_audio}",
                                "format": fmt,
                            },
                        }
                    ],
                }
            ],
            "stream": False,
            "extra_body": {"asr_options": {"enable_itn": True}},
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                self.DASHSCOPE_COMPAT_URL,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=payload,
            )
        if resp.status_code != 200:
            raise ProviderError(f"Qwen3-ASR DashScope {resp.status_code}: {resp.text[:220]}")
        body = resp.json()
        try:
            transcript = str(body["choices"][0]["message"]["content"] or "").strip()
        except Exception as exc:
            raise ProviderResponseError(f"Unexpected DashScope Qwen3-ASR response: {exc}") from exc
        if not transcript:
            raise NoSpeechDetectedError("No clear speech detected.")
        return {"transcript": transcript, "language": "auto", "confidence": 0.95}

    async def _transcribe_hf_router(self, audio_bytes: bytes, mime_type: str, hf_key: str) -> dict[str, Any]:
        model_id = self.model if "/" in self.model else "Qwen/Qwen3-ASR-1.7B"
        url = f"{self.HF_ROUTER_BASE}/{model_id}"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {hf_key}", "Content-Type": mime_type},
                content=audio_bytes,
            )
        if resp.status_code != 200:
            raise ProviderError(f"Qwen3-ASR HF {resp.status_code}: {resp.text[:220]}")
        body = resp.json()
        transcript = ""
        if isinstance(body, dict):
            transcript = str(body.get("text") or body.get("transcript") or "").strip()
        elif isinstance(body, list) and body:
            transcript = str(body[0].get("text") or "").strip()
        if not transcript:
            raise NoSpeechDetectedError("No clear speech detected.")
        return {"transcript": transcript, "language": "auto", "confidence": 0.92}

    def _transcribe_local_sync(self, audio_bytes: bytes, ext: str) -> dict[str, Any]:
        from qwen_asr import Qwen3ASRModel

        model_id = self.model if "/" in self.model else "Qwen/Qwen3-ASR-0.6B"
        asr = _LOCAL_QWEN_CACHE.get(model_id)
        if asr is None:
            asr = Qwen3ASRModel.from_pretrained(model_id, device_map="auto")
            _LOCAL_QWEN_CACHE[model_id] = asr

        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
                tmp.write(audio_bytes)
                tmp_path = tmp.name
            results = asr.transcribe(audio=tmp_path)
            first = results[0] if isinstance(results, list) and results else results
            text = str(first.get("text") if isinstance(first, dict) else getattr(first, "text", "") or "").strip()
            lang = str(first.get("language") if isinstance(first, dict) else getattr(first, "language", "auto") or "auto")
            if not text:
                raise NoSpeechDetectedError("No clear speech detected.")
            return {"transcript": text, "language": lang, "confidence": 0.94}
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
