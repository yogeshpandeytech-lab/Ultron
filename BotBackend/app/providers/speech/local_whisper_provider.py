from __future__ import annotations

import asyncio
import io
import logging
from threading import Lock

from app.config import settings
from app.core.exceptions import (
    NoSpeechDetectedError,
    ProviderError,
    ProviderResponseError,
)

logger = logging.getLogger(__name__)


class LocalWhisperSTTProvider:
    """Transcribes complete microphone turns with a locally hosted Whisper model."""

    def __init__(
        self,
        *,
        model_size: str | None = None,
        device: str | None = None,
        compute_type: str | None = None,
    ) -> None:
        self.model_size = model_size or settings.VOICE_STT_MODEL
        self.device = device or settings.VOICE_STT_DEVICE
        self.compute_type = compute_type or settings.VOICE_STT_COMPUTE_TYPE
        self._model = None
        self._model_lock = Lock()

    async def transcribe(self, audio_bytes: bytes) -> dict[str, str]:
        if not audio_bytes:
            raise NoSpeechDetectedError("No audio was received. Please try speaking again.")

        return await asyncio.to_thread(self._transcribe_sync, audio_bytes)

    def _load_model(self):
        if self._model is None:
            with self._model_lock:
                if self._model is None:
                    try:
                        import av

                        # Compatibility patch for PyAV >=19 with faster-whisper:
                        # PyAV >=19 removed metadata_errors kwarg, but faster-whisper passes metadata_errors="ignore"
                        _orig_av_open = av.open

                        def _safe_av_open(*args, **kwargs):
                            try:
                                return _orig_av_open(*args, **kwargs)
                            except TypeError as exc:
                                if "metadata_errors" in str(exc) and "metadata_errors" in kwargs:
                                    kwargs.pop("metadata_errors", None)
                                    return _orig_av_open(*args, **kwargs)
                                raise

                        av.open = _safe_av_open

                        from faster_whisper import WhisperModel
                    except ImportError as exc:
                        logger.exception("Local Whisper dependency is not installed.")
                        raise ProviderError(
                            "Local voice transcription is not installed on the backend."
                        ) from exc

                    try:
                        self._model = WhisperModel(
                            self.model_size,
                            device=self.device,
                            compute_type=self.compute_type,
                        )
                    except Exception as exc:
                        logger.exception(
                            "Could not load local Whisper model",
                            extra={"model": self.model_size, "device": self.device},
                        )
                        raise ProviderError(
                            "The local voice transcription model could not be loaded."
                        ) from exc
        return self._model

    def _transcribe_sync(self, audio_bytes: bytes) -> dict[str, str]:
        if not audio_bytes:
            raise NoSpeechDetectedError("No audio was received. Please try speaking again.")

        logger.info(
            "Transcribing audio turn: %d bytes (header: %s)",
            len(audio_bytes),
            audio_bytes[:16].hex() if len(audio_bytes) >= 16 else audio_bytes.hex(),
        )

        try:
            model = self._load_model()
            decode_prompt = (
                "ULTRON voice assistant command in English, Hindi, or Hinglish. "
                "Chrome, Outlook, YouTube, Gmail, settings, screenshot, notepad."
            )
            try:
                segments, info = model.transcribe(
                    io.BytesIO(audio_bytes),
                    task="transcribe",
                    beam_size=3,
                    vad_filter=True,
                    vad_parameters={"min_silence_duration_ms": 350},
                    condition_on_previous_text=False,
                    initial_prompt=decode_prompt,
                )
                transcript = " ".join(segment.text.strip() for segment in segments).strip()
            except Exception as vad_exc:
                logger.debug("VAD-filtered whisper decode fell back cleanly: %s", type(vad_exc).__name__)
                segments, info = model.transcribe(
                    io.BytesIO(audio_bytes),
                    task="transcribe",
                    beam_size=3,
                    vad_filter=False,
                    condition_on_previous_text=False,
                    initial_prompt=decode_prompt,
                )
                transcript = " ".join(segment.text.strip() for segment in segments).strip()
            detected_language = getattr(info, "language", None) or "en"
            lang_prob = float(getattr(info, "language_probability", 1.0) or 0.0)

            # Retry with English/Hindi priors when short Hinglish/English turns
            # mis-detect as low-probability unrelated languages (e.g. 'nn') or yield empty text.
            if not transcript or (lang_prob < 0.55 and detected_language not in {"en", "hi"}):
                for fallback_lang in ("en", "hi"):
                    retry_segments, retry_info = model.transcribe(
                        io.BytesIO(audio_bytes),
                        task="transcribe",
                        language=fallback_lang,
                        beam_size=3,
                        vad_filter=False,
                        condition_on_previous_text=False,
                        no_speech_threshold=0.75,
                        initial_prompt=decode_prompt,
                    )
                    retry_text = " ".join(segment.text.strip() for segment in retry_segments).strip()
                    if retry_text:
                        transcript = retry_text
                        info = retry_info
                        break
        except ProviderError:
            raise
        except Exception as exc:
            err_str = str(exc)
            if "InvalidDataError" in err_str or "Invalid data" in err_str or "End of file" in err_str:
                logger.warning(
                    "Audio stream was truncated or invalid (%d bytes): %s",
                    len(audio_bytes),
                    err_str,
                )
                raise NoSpeechDetectedError(
                    "No clear speech detected. Please speak closer to the microphone and try again."
                ) from exc

            logger.exception("Local Whisper could not decode or transcribe the audio turn.")
            raise ProviderResponseError(
                "The recorded audio could not be transcribed. Please try again."
            ) from exc

        if not transcript:
            raise NoSpeechDetectedError("No speech was detected. Please try speaking again.")

        return {
            "transcript": transcript,
            "language": info.language,
        }
