"""Supertone Supertonic-3 local ONNX Text-to-Speech provider.

Supports ``Supertone/supertonic-3`` (31 languages, 10 preset voices M1-M5 / F1-F5)
via the official ``supertonic`` Python SDK running locally on ONNX Runtime CPU.
"""

from __future__ import annotations

import asyncio
import io
import logging
import unicodedata
from functools import lru_cache
from threading import Lock
from typing import Any

from app.core.exceptions import ProviderError, ProviderResponseError

from app.utils.hinglish_speech import hinglish_to_devanagari

logger = logging.getLogger(__name__)

SUPERTONIC_VOICES = ("M1", "M2", "M3", "M4", "M5", "F1", "F2", "F3", "F4", "F5")


def _parse_model_and_voice(model_spec: str | None, default_voice: str = "M1") -> tuple[str, str]:
    raw = (model_spec or "supertonic-3").strip()
    if "/" in raw:
        left, right = raw.split("/", 1)
        cand_voice = right.strip().upper()
        if cand_voice in SUPERTONIC_VOICES:
            return (left.strip() or "supertonic-3"), cand_voice
        if left.strip().lower() == "supertone":
            return right.strip() or "supertonic-3", default_voice
    return "supertonic-3", default_voice


def _is_devanagari(text: str) -> bool:
    return any("\u0900" <= ch <= "\u097f" for ch in (text or ""))


def _speakable(text: str) -> str:
    """Without emoji and similar signs: one of them made the whole answer fail."""
    return "".join(
        ch for ch in text if ch == "°" or (ch != "\ufe0f" and unicodedata.category(ch) not in {"So", "Me", "Sk"})
    ).strip()


@lru_cache(maxsize=2)
def get_supertonic_provider(model: str) -> SupertonicTTSProvider:
    """One loaded model per process: loading takes about five seconds."""
    return SupertonicTTSProvider(model=model)


class SupertonicTTSProvider:
    """Local neural ONNX TTS backed by Supertone/supertonic-3."""

    def __init__(
        self,
        *,
        model: str = "supertonic-3",
        voice: str = "M1",
        speed: float = 1.05,
        total_steps: int = 8,
    ) -> None:
        base_model, parsed_voice = _parse_model_and_voice(model, voice)
        self.model_name = base_model
        self.voice_name = parsed_voice
        self.speed = float(speed)
        self.total_steps = int(total_steps)
        self._tts: Any = None
        self._styles: dict[str, Any] = {}
        self._lock = Lock()

    def _load(self):
        if self._tts is None:
            with self._lock:
                if self._tts is None:
                    try:
                        from supertonic import TTS
                    except ImportError as exc:
                        raise ProviderError(
                            "Supertonic TTS SDK is not installed (`pip install supertonic`)."
                        ) from exc
                    try:
                        self._tts = TTS(model=self.model_name, auto_download=True)
                    except Exception as exc:
                        raise ProviderError(f"Could not initialize Supertonic-3 TTS: {exc}") from exc
        return self._tts

    def _get_style(self, voice_name: str):
        tts = self._load()
        key = (voice_name or self.voice_name).upper()
        if key not in self._styles:
            with self._lock:
                if key not in self._styles:
                    self._styles[key] = tts.get_voice_style(voice_name=key)
        return self._styles[key]

    def warm_up(self) -> str:
        """Eagerly load ONNX graphs and default voice style."""
        self._get_style(self.voice_name)
        return f"Supertonic-3 ({self.model_name}, voice={self.voice_name}) loaded"

    def _synthesize_sync(self, text: str, language: str | None = None) -> bytes:
        import numpy as np
        import soundfile as sf

        clean = _speakable(text or "")
        if not clean:
            return b""
        clean = hinglish_to_devanagari(clean)
        lang = (language or "").strip().lower().split("-", 1)[0]
        if _is_devanagari(clean):
            lang = "hi"
        elif len(lang) != 2 or lang == "hi":
            # Callers also pass names such as "english" or "hinglish"; text without any Hindi is English.
            lang = "en"

        tts = self._load()
        style = self._get_style(self.voice_name)
        try:
            wav, _dur = tts.synthesize(
                clean,
                voice_style=style,
                total_steps=self.total_steps,
                speed=self.speed,
                lang=lang,
            )
        except Exception as exc:
            raise ProviderResponseError(f"Supertonic-3 synthesis failed: {exc}") from exc

        arr = np.asarray(wav, dtype=np.float32).squeeze()
        if arr.size == 0:
            raise ProviderResponseError("Supertonic-3 produced empty audio output.")
        sample_rate = int(getattr(tts, "sample_rate", 44100) or 44100)
        buf = io.BytesIO()
        sf.write(buf, arr, sample_rate, format="WAV", subtype="PCM_16")
        return buf.getvalue()

    async def generate_speech(self, text: str, language: str | None = None) -> bytes:
        return await asyncio.to_thread(self._synthesize_sync, text, language)
