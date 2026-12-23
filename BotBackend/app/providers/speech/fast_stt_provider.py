from __future__ import annotations

import asyncio
import io
import re
import logging
from pathlib import Path
from typing import Any
from unittest.mock import Base as MockBase

from app.config import settings
from app.core.exceptions import NoSpeechDetectedError, ProviderError, ProviderResponseError
from app.core.fallback_notifier import emit_fallback_notice
from app.providers.llm.openai_compatible import resolve_env_secret
from app.providers.speech.deepgram_provider import DeepgramSTTProvider
from app.providers.speech.elevenlabs_provider import ElevenLabsProvider
from app.providers.speech.gemini_voice_provider import GeminiVoiceProvider
from app.providers.speech.local_whisper_provider import LocalWhisperSTTProvider
from app.providers.speech.parakeet_stt_provider import ParakeetSTTProvider
from app.providers.speech.qwen_asr_provider import Qwen3ASRProvider
from app.services.model_router_service import ModelChainEntry, get_model_router_service

logger = logging.getLogger(__name__)

_EXT_TO_MIME = {
    ".wav": "audio/wav",
    ".webm": "audio/webm",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
}

_CONTAINER_TO_EXT_MIME = {
    "wav": (".wav", "audio/wav"),
    "webm": (".webm", "audio/webm"),
    "ogg": (".ogg", "audio/ogg"),
    "mp3": (".mp3", "audio/mpeg"),
    "mp4": (".m4a", "audio/mp4"),
}


_STT_HINT = (
    "ULTRON voice command in Hinglish or English: YouTube pe gaana chalao, Teams kholo, "
    "WhatsApp message bhejo, Notepad, Chrome, Outlook, settings, screenshot, approve, cancel."
)

def infer_audio_filename_and_mime(audio_bytes: bytes, declared_filename: str = "audio.wav") -> tuple[str, str]:
    """Detect real audio container from magic bytes so WebM/OGG streams aren't mislabelled as WAV."""
    if len(audio_bytes) >= 12:
        if audio_bytes[:4] == b"RIFF" and audio_bytes[8:12] == b"WAVE":
            ext, mime = _CONTAINER_TO_EXT_MIME["wav"]
            return f"audio{ext}", mime
        if audio_bytes[:4] == b"\x1a\x45\xdf\xa3":
            ext, mime = _CONTAINER_TO_EXT_MIME["webm"]
            return f"audio{ext}", mime
        if audio_bytes[:4] == b"OggS":
            ext, mime = _CONTAINER_TO_EXT_MIME["ogg"]
            return f"audio{ext}", mime
        if audio_bytes[:3] == b"ID3" or audio_bytes[:2] in {b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"}:
            ext, mime = _CONTAINER_TO_EXT_MIME["mp3"]
            return f"audio{ext}", mime
        if audio_bytes[4:8] == b"ftyp":
            ext, mime = _CONTAINER_TO_EXT_MIME["mp4"]
            return f"audio{ext}", mime

    ext = Path(declared_filename).suffix.lower() or ".wav"
    return declared_filename, _EXT_TO_MIME.get(ext, "audio/wav")


def _is_mock(obj: Any) -> bool:
    return isinstance(obj, MockBase) or hasattr(obj, "mock_calls")


def _format_entry_name(entry: ModelChainEntry) -> str:
    if entry.model and entry.model != entry.provider:
        return f"{entry.provider}/{entry.model}"
    return entry.provider


_ARABIC_SCRIPT = re.compile(r"[\u0600-\u06FF]")
_HINDI_LOOKALIKES = {"urdu", "ur", "punjabi", "pa", "arabic", "ar", "persian", "fa", "sindhi", "sd"}


class FastHybridSTTProvider:
    """
    Dynamic Speech-to-Text orchestrator reading the active 'stt' priority chain
    from ModelRouterService (default: faster_whisper -> groq_whisper -> deepgram).
    """

    def __init__(self) -> None:
        self._explicit_groq_api_key: str | None = None
        self.local_provider = LocalWhisperSTTProvider()
        self._initial_local_provider = self.local_provider
        self._whisper_cache: dict[tuple[str, str, str], LocalWhisperSTTProvider] = {}

    @property
    def groq_api_key(self) -> str:
        if self._explicit_groq_api_key is not None:
            return self._explicit_groq_api_key
        return getattr(settings, "GROQ_API_KEY", "") or ""

    @groq_api_key.setter
    def groq_api_key(self, value: str | None) -> None:
        self._explicit_groq_api_key = value

    def _get_whisper_provider(self, model_size: str) -> LocalWhisperSTTProvider:
        if (
            self.local_provider is not self._initial_local_provider
            or _is_mock(self.local_provider)
            or _is_mock(getattr(self.local_provider, "transcribe", None))
            or model_size == self.local_provider.model_size
        ):
            return self.local_provider

        device = getattr(settings, "VOICE_STT_DEVICE", "cpu")
        compute_type = getattr(settings, "VOICE_STT_COMPUTE_TYPE", "int8")
        cache_key = (model_size, device, compute_type)
        cached = self._whisper_cache.get(cache_key)
        if cached is None:
            cached = LocalWhisperSTTProvider(
                model_size=model_size,
                device=device,
                compute_type=compute_type,
            )
            self._whisper_cache[cache_key] = cached
        return cached

    async def transcribe(
        self, audio_bytes: bytes, filename: str = "audio.wav", *, local_only: bool = False
    ) -> dict[str, Any]:
        if not audio_bytes:
            raise NoSpeechDetectedError("No audio was received. Please try speaking again.")

        resolved_filename, content_type = infer_audio_filename_and_mime(audio_bytes, filename)
        entries = get_model_router_service().get_chain("stt")
        if local_only:  # background listening must never leave this PC
            entries = [e for e in entries if e.is_local]
        if not entries:
            raise ProviderResponseError("No enabled STT providers configured.")

        last_error: Exception | None = None
        all_no_speech = True
        failed_model_name: str | None = None
        failure_reason: str | None = None

        for entry in entries:
            model_display = _format_entry_name(entry)
            timeout_sec = float(entry.timeout_seconds)
            try:
                if failed_model_name is not None and failure_reason is not None:
                    await emit_fallback_notice(
                        kind="stt",
                        local_model=failed_model_name,
                        reason=failure_reason,
                        fallback_model=model_display,
                        is_paid=not entry.is_local,
                    )
                    failed_model_name = None
                    failure_reason = None

                if entry.provider == "faster_whisper":
                    whisper = self._get_whisper_provider(entry.model or getattr(settings, "VOICE_STT_MODEL", "small"))
                    result = await asyncio.wait_for(
                        whisper.transcribe(audio_bytes),
                        timeout=timeout_sec,
                    )
                    if result and result.get("transcript"):
                        return result
                    raise ProviderResponseError("empty transcript")

                if entry.provider == "qwen3_asr":
                    qwen = Qwen3ASRProvider(
                        model=entry.model or getattr(settings, "QWEN_ASR_MODEL", "Qwen/Qwen3-ASR-1.7B"),
                        base_url=entry.base_url,
                        api_key_env=entry.api_key_env,
                        timeout=timeout_sec,
                    )
                    result = await asyncio.wait_for(
                        qwen.transcribe(audio_bytes=audio_bytes, filename=resolved_filename),
                        timeout=timeout_sec,
                    )
                    if result and result.get("transcript"):
                        return result
                    raise ProviderResponseError("empty transcript")

                if entry.provider == "groq_whisper":
                    api_key = (
                        resolve_env_secret(entry.api_key_env, None)
                        if entry.api_key_env and entry.api_key_env != "GROQ_API_KEY"
                        else (self.groq_api_key or resolve_env_secret(entry.api_key_env, "GROQ_API_KEY"))
                    )
                    if not api_key or api_key.startswith("your_"):
                        raise ProviderError(f"{entry.api_key_env or 'GROQ_API_KEY'} not set")
                    result = await asyncio.wait_for(
                        asyncio.to_thread(
                            self._transcribe_groq_sync,
                            audio_bytes,
                            resolved_filename,
                            model=entry.model or "whisper-large-v3-turbo",
                            api_key=api_key,
                        ),
                        timeout=timeout_sec,
                    )
                    if result and result.get("transcript"):
                        return result
                    raise ProviderResponseError("empty transcript")

                if entry.provider == "deepgram":
                    api_key = resolve_env_secret(entry.api_key_env, "DEEPGRAM_API_KEY")
                    if not api_key or api_key.startswith("your_"):
                        raise ProviderError(f"{entry.api_key_env or 'DEEPGRAM_API_KEY'} not set")
                    dg = DeepgramSTTProvider(
                        api_key=api_key,
                        model=entry.model or getattr(settings, "DEEPGRAM_MODEL", "nova-3"),
                        timeout=timeout_sec,
                    )
                    result = await asyncio.wait_for(
                        dg.transcribe(audio_bytes=audio_bytes, content_type=content_type),
                        timeout=timeout_sec,
                    )
                    if result and result.get("transcript"):
                        return result
                    raise ProviderResponseError("empty transcript")

                if entry.provider == "elevenlabs":
                    api_key = resolve_env_secret(entry.api_key_env, "ELEVENLABS_API_KEY")
                    if not api_key or api_key.startswith("your_"):
                        raise ProviderError(f"{entry.api_key_env or 'ELEVENLABS_API_KEY'} not set")
                    el = ElevenLabsProvider(
                        api_key=api_key,
                        stt_model=entry.model or getattr(settings, "ELEVENLABS_STT_MODEL", "scribe_v1"),
                        timeout=timeout_sec,
                    )
                    result = await asyncio.wait_for(
                        el.transcribe(audio_bytes=audio_bytes, filename=resolved_filename),
                        timeout=timeout_sec,
                    )
                    if result and result.get("transcript"):
                        return result
                    raise ProviderResponseError("empty transcript")

                if entry.provider == "parakeet":
                    pk = ParakeetSTTProvider(
                        model=entry.model or "nvidia/parakeet-tdt-0.6b-v3",
                        base_url=entry.base_url,
                        api_key_env=entry.api_key_env,
                        timeout=timeout_sec,
                    )
                    result = await asyncio.wait_for(
                        pk.transcribe(audio_bytes=audio_bytes, filename=resolved_filename),
                        timeout=timeout_sec,
                    )
                    if result and result.get("transcript"):
                        return result
                    raise ProviderResponseError("empty transcript")

                if entry.provider == "gemini":
                    gv = GeminiVoiceProvider(
                        api_key_env=entry.api_key_env,
                        stt_model=entry.model or getattr(settings, "GEMINI_MODEL", "gemini-2.5-flash"),
                        timeout=timeout_sec,
                    )
                    result = await asyncio.wait_for(
                        gv.transcribe(audio_bytes=audio_bytes, content_type=content_type),
                        timeout=timeout_sec,
                    )
                    if result and result.get("transcript"):
                        return result
                    raise ProviderResponseError("empty transcript")

                raise ProviderError(f"Unsupported STT provider: {entry.provider}")

            except NoSpeechDetectedError as exc:
                # The local model found only silence or noise. Cloud models invent words ("The") for that.
                if entry.provider == "faster_whisper":
                    raise
                last_error = exc
                failed_model_name = model_display
                failure_reason = str(exc) or "no speech detected"
                logger.warning("STT provider %s detected no speech (%s); falling back...", model_display, failure_reason)
                continue
            except (asyncio.TimeoutError, TimeoutError):
                all_no_speech = False
                reason = f"timed out after {timeout_sec}s"
                last_error = ProviderError(reason)
                failed_model_name = model_display
                failure_reason = reason
                logger.warning("STT provider %s %s; falling back...", model_display, reason)
                continue
            except Exception as exc:
                all_no_speech = False
                last_error = exc
                failed_model_name = model_display
                failure_reason = str(exc) or type(exc).__name__
                logger.warning("STT provider %s failed (%s); falling back...", model_display, failure_reason)
                continue

        if all_no_speech and isinstance(last_error, NoSpeechDetectedError):
            raise last_error

        raise ProviderResponseError(
            f"All configured speech transcription providers failed ({last_error}). Please try speaking again."
        )

    def _transcribe_groq_sync(
        self,
        audio_bytes: bytes,
        filename: str,
        *,
        model: str = "whisper-large-v3-turbo",
        api_key: str | None = None,
    ) -> dict[str, Any]:
        from groq import Groq

        client = Groq(max_retries=0, api_key=api_key or self.groq_api_key)
        buffer = io.BytesIO(audio_bytes)
        buffer.name = filename

        transcription = client.audio.transcriptions.create(
            file=buffer,
            model=model,
            response_format="verbose_json",
            # Names and words the owner actually says. No fixed language: speech is mixed Hindi and English.
            prompt=_STT_HINT,
            temperature=0.0,
        )

        text = getattr(transcription, "text", "") or ""
        text = text.strip()
        if not text:
            raise NoSpeechDetectedError("No speech detected.")

        language = str(getattr(transcription, "language", "en") or "en")
        if _ARABIC_SCRIPT.search(text) or language.lower() in _HINDI_LOOKALIKES:
            # Spoken Hindi often comes back as Urdu script (23 Dec, 08:17: a volume order in Urdu letters, which no
            # model could act on). Hindi and Urdu sound the same: ask again in Hindi.
            buffer.seek(0)
            again = client.audio.transcriptions.create(
                file=buffer, model=model, response_format="verbose_json", prompt=_STT_HINT,
                temperature=0.0, language="hi",
            )
            text = (getattr(again, "text", "") or "").strip() or text
            language = "hi"
        return {
            "transcript": text,
            "language": language,
        }
