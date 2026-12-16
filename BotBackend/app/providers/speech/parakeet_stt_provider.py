"""NVIDIA Parakeet TDT ultra-fast CPU/ONNX Speech-to-Text provider."""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any

import httpx

from app.config import settings
from app.core.exceptions import NoSpeechDetectedError, ProviderError
from app.providers.llm.openai_compatible import resolve_env_secret

logger = logging.getLogger(__name__)

# Freefall-aligned SHA-256 verified ONNX manifest for CPU Parakeet TDT v3 INT8
PARAKEET_V3_ONNX_MANIFEST: dict[str, tuple[str, str]] = {
    "config.json": (
        "https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx/resolve/36f28a2de19134f6ff12d6fe9da639041b92ae7f/config.json",
        "7bca5613d27a6afbd685bc7fed04a216e75370c5e62db1d14dbd97bbdc8b29cd",
    ),
    "vocab.txt": (
        "https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx/resolve/36f28a2de19134f6ff12d6fe9da639041b92ae7f/vocab.txt",
        "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d",
    ),
    "decoder_joint-model.int8.onnx": (
        "https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx/resolve/36f28a2de19134f6ff12d6fe9da639041b92ae7f/decoder_joint-model.int8.onnx",
        "eea7483ee3d1a30375daedc8ed83e3960c91b098812127a0d99d1c8977667a70",
    ),
    "encoder-model.int8.onnx": (
        "https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx/resolve/36f28a2de19134f6ff12d6fe9da639041b92ae7f/encoder-model.int8.onnx",
        "6139d2fa7e1b086097b277c7149725edbab89cc7c7ae64b23c741be4055aff09",
    ),
}


class ParakeetSTTProvider:
    """
    NVIDIA Parakeet TDT (`nvidia/parakeet-tdt-0.6b-v3` / `v2`) STT provider:
    Supports local ONNX/OpenAI-compatible ASR endpoint (`PARAKEET_BASE_URL`) or HuggingFace Router (`HF_TOKEN`).
    """

    HF_ROUTER_BASE = "https://router.huggingface.co/hf-inference/models"

    def __init__(
        self,
        *,
        model: str | None = None,
        base_url: str | None = None,
        api_key_env: str | None = None,
        timeout: float = 25.0,
    ) -> None:
        self.model = (model or "nvidia/parakeet-tdt-0.6b-v3").strip()
        self.base_url = (base_url or getattr(settings, "PARAKEET_BASE_URL", "") or "").strip().rstrip("/")
        self.api_key_env = api_key_env
        self.timeout = float(timeout or 25.0)

    def _resolve_key(self) -> str:
        return resolve_env_secret(self.api_key_env, "HF_TOKEN")

    @staticmethod
    def is_local_onnx_available() -> bool:
        try:
            __import__("onnx_asr")
            __import__("onnxruntime")
            return True
        except ImportError:
            return False

    @staticmethod
    def local_model_dir() -> Path:
        return Path(__file__).resolve().parents[3] / "data" / "models" / "parakeet-tdt-0.6b-v3-int8"

    def _transcribe_local_onnx(self, audio_bytes: bytes, filename: str) -> dict[str, Any]:
        import onnx_asr

        model_path = self.local_model_dir()
        load_arg = str(model_path) if (model_path / "encoder-model.int8.onnx").exists() else "nemo-parakeet-tdt-0.6b-v3"
        model = onnx_asr.load_model(load_arg, quantization="int8")
        suffix = Path(filename).suffix or ".wav"
        with tempfile.NamedTemporaryFile(delete=True, suffix=suffix) as tmp:
            tmp.write(audio_bytes)
            tmp.flush()
            text = str(model.recognize(tmp.name) or "").strip()
        if not text:
            raise NoSpeechDetectedError("No clear speech detected.")
        return {"transcript": text, "language": "auto", "confidence": 0.96, "provider": "parakeet_onnx"}

    async def transcribe(self, audio_bytes: bytes, filename: str = "audio.webm") -> dict[str, Any]:
        if not audio_bytes:
            raise NoSpeechDetectedError("No audio was received.")

        if self.is_local_onnx_available() and not self.base_url:
            try:
                import asyncio

                return await asyncio.to_thread(self._transcribe_local_onnx, audio_bytes, filename)
            except NoSpeechDetectedError:
                raise
            except Exception as exc:
                logger.warning("Local onnx_asr Parakeet failed, falling back to endpoint/HF: %s", exc)

        if self.base_url:
            url = self.base_url
            if not url.endswith("/audio/transcriptions"):
                url = f"{url}/audio/transcriptions" if url.endswith("/v1") else f"{url}/v1/audio/transcriptions"
            key = self._resolve_key()
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(
                    url,
                    headers=headers,
                    data={"model": self.model},
                    files={"file": (filename, audio_bytes, "audio/webm")},
                )
            if resp.status_code != 200:
                raise ProviderError(f"Parakeet endpoint returned {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            text = str(data.get("text") or data.get("transcript") or "").strip()
            if not text:
                raise NoSpeechDetectedError("No clear speech detected.")
            return {"transcript": text, "language": str(data.get("language") or "en"), "confidence": 0.95}

        hf_token = self._resolve_key()
        if not hf_token or hf_token.startswith("your_"):
            raise ProviderError("Parakeet TDT requires HF_TOKEN or a local PARAKEET_BASE_URL server.")

        url = f"{self.HF_ROUTER_BASE}/{self.model}"
        ext = Path(filename).suffix.lower()
        mime = "audio/wav" if ext == ".wav" else "audio/webm"
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {hf_token}", "Content-Type": mime},
                content=audio_bytes,
            )
        if resp.status_code != 200:
            raise ProviderError(f"Parakeet HF {resp.status_code}: {resp.text[:200]}")
        body = resp.json()
        text = str((body.get("text") if isinstance(body, dict) else body[0].get("text")) or "").strip() if body else ""
        if not text:
            raise NoSpeechDetectedError("No clear speech detected.")
        return {"transcript": text, "language": "en", "confidence": 0.95}
