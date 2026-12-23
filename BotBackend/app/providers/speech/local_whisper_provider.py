from __future__ import annotations

import asyncio
import io
import logging
import os
from threading import Event, Lock
from typing import Any

from app.config import settings
from app.core.exceptions import (
    NoSpeechDetectedError,
    ProviderError,
    ProviderResponseError,
)

logger = logging.getLogger(__name__)


# Words of everyday commands, so the small model spells them right. No song names: it would invent them.
_HINDI_HINT = "यूट्यूब, गाना चलाओ, गाना रोको, नोटपैड में लिखो, खोलो, बंद करो, सर्च करो"


# Used while the chosen model is not fully on this PC.
_SMALLER_MODELS = ("small", "base")

# One Whisper model in memory for the whole process, and one recording at a time: more would only fill the RAM
# and make every recording slower.
_loaded: tuple[tuple[str, str, str], Any] | None = None
_load_lock = Lock()
_turn_lock = Lock()


class _Abandoned(ProviderError):
    """Nobody waits for this recording any more."""


def _path_on_disk(model_size: str) -> str | None:
    """Folder of a completely downloaded model. Never goes online."""
    if os.path.isdir(model_size):
        return model_size
    try:
        from faster_whisper.utils import download_model

        path = download_model(model_size, local_files_only=True)
    except Exception:
        return None
    return path if os.path.isfile(os.path.join(path, "model.bin")) else None


def _shared_model(whisper_class: Any, model_size: str, device: str, compute_type: str) -> Any:
    """The chosen model, or a smaller one that is on this PC.

    A voice turn must not start a download of gigabytes: it made every command wait for minutes and then fail.
    """
    global _loaded
    with _load_lock:
        name, path = model_size, _path_on_disk(model_size)
        if path is None:
            name, path = next(
                ((size, found) for size in _SMALLER_MODELS if (found := _path_on_disk(size))), (model_size, None)
            )
        key = (name, device, compute_type)
        if _loaded is not None and _loaded[0] == key:
            return _loaded[1]
        if name != model_size:
            logger.warning("Voice model '%s' is not downloaded on this PC; using '%s'", model_size, name)
        _loaded = None  # free the old model before the new one takes its place
        try:
            # Only a PC without any voice model downloads one here.
            model = whisper_class(path or model_size, device=device, compute_type=compute_type)
        except Exception as exc:
            logger.exception("Could not load local Whisper model", extra={"model": name, "device": device})
            raise ProviderError("The local voice transcription model could not be loaded.") from exc
        _loaded = (key, model)
        return model


def _join(segments: Any, stop: Event) -> str:
    """The text. Segments are decoded while they are read, so an abandoned recording stops here."""
    words = []
    for segment in segments:
        if stop.is_set():
            raise _Abandoned("The recording is no longer needed.")
        words.append(segment.text.strip())
    return " ".join(words).strip()



# Below this loudness (0..1) the recording holds no sound at all, not just no words.
SILENT_PEAK = 0.003
SILENT_MIC_MESSAGE = (
    "The microphone sent only silence. Check that the right mic is selected and not muted: "
    "a Bluetooth headset in music mode sends silence."
)


def _is_silent(audio_bytes: bytes) -> bool:
    """True when the recording is pure silence, which means the mic is off, muted or the wrong one."""
    try:
        import io

        from faster_whisper.audio import decode_audio

        samples = decode_audio(io.BytesIO(audio_bytes))
        peak = float(abs(samples).max()) if len(samples) else 0.0
    except Exception:
        return False  # cannot tell; keep the usual "no speech" message
    logger.info("Recording peak level %.4f", peak)
    return peak < SILENT_PEAK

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

        stop = Event()
        try:
            return await asyncio.to_thread(self._transcribe_in_turn, audio_bytes, stop)
        except asyncio.CancelledError:
            # A timeout leaves the thread running; without this, late recordings piled up and filled the CPU.
            stop.set()
            raise

    def _transcribe_in_turn(self, audio_bytes: bytes, stop: Event) -> dict[str, str]:
        while not _turn_lock.acquire(timeout=0.2):
            if stop.is_set():
                raise _Abandoned("The recording is no longer needed.")
        try:
            if stop.is_set():
                raise _Abandoned("The recording is no longer needed.")
            return self._transcribe_sync(audio_bytes, stop)
        finally:
            _turn_lock.release()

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

                    return _shared_model(WhisperModel, self.model_size, self.device, self.compute_type)
        return self._model

    def _transcribe_sync(self, audio_bytes: bytes, stop: Event | None = None) -> dict[str, str]:
        stop = stop or Event()
        if not audio_bytes:
            raise NoSpeechDetectedError("No audio was received. Please try speaking again.")

        logger.info(
            "Transcribing audio turn: %d bytes (header: %s)",
            len(audio_bytes),
            audio_bytes[:16].hex() if len(audio_bytes) >= 16 else audio_bytes.hex(),
        )

        try:
            model = self._load_model()
            try:
                options: dict[str, Any] = {
                    "task": "transcribe",
                    "beam_size": 3,
                    "vad_filter": True,
                    "vad_parameters": {"min_silence_duration_ms": 350},
                    "condition_on_previous_text": False,
                    "no_repeat_ngram_size": 3,  # without this an unclear word can repeat for the whole clip
                    "temperature": 0.0,  # no re-decoding at higher temperatures: on a CPU it takes a minute
                }
                # The language is known before any text is made (the segments are decoded only when read).
                segments, info = model.transcribe(io.BytesIO(audio_bytes), **options)
                sure = float(getattr(info, "language_probability", 1.0) or 0.0)
                if getattr(info, "duration_after_vad", None) != 0 and not (info.language == "en" and sure >= 0.6):
                    # The owner speaks Hindi or English. Short Hindi was heard as Japanese or Urdu ("gaana roko").
                    segments, info = model.transcribe(
                        io.BytesIO(audio_bytes), **options, language="hi", initial_prompt=_HINDI_HINT
                    )
                transcript = _join(segments, stop)
            except _Abandoned:
                raise
            except Exception as vad_exc:
                logger.debug("VAD-filtered whisper decode fell back cleanly: %s", type(vad_exc).__name__)
                segments, info = model.transcribe(
                    io.BytesIO(audio_bytes),
                    task="transcribe",
                    beam_size=3,
                    vad_filter=False,
                    condition_on_previous_text=False,
                    no_repeat_ngram_size=3,  # without this an unclear word can repeat for the whole clip
                    temperature=0.0,  # no re-decoding at higher temperatures: on a CPU it takes a minute
                )
                transcript = _join(segments, stop)
            detected_language = getattr(info, "language", None) or "en"
            lang_prob = float(getattr(info, "language_probability", 1.0) or 0.0)

            # Retry with English/Hindi priors when short Hinglish/English turns
            # mis-detect as low-probability unrelated languages (e.g. 'nn') or yield empty text.
            # If the voice filter kept nothing, there is no speech: forcing a language would only invent words.
            silent = getattr(info, "duration_after_vad", None) == 0
            if not silent and (not transcript or (lang_prob < 0.55 and detected_language not in {"en", "hi"})):
                for fallback_lang in ("en", "hi"):
                    retry_segments, retry_info = model.transcribe(
                        io.BytesIO(audio_bytes),
                        task="transcribe",
                        language=fallback_lang,
                        beam_size=3,
                        vad_filter=False,
                        condition_on_previous_text=False,
                        no_repeat_ngram_size=3,  # without this an unclear word can repeat for the whole clip
                        temperature=0.0,  # no re-decoding at higher temperatures: on a CPU it takes a minute
                        no_speech_threshold=0.75,
                    )
                    retry_text = _join(retry_segments, stop)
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

        # Voice was heard but no words means this model failed, not that nothing was said:
        # report it as a failure so the next provider gets the audio.
        if not transcript and float(getattr(info, "duration_after_vad", 0) or 0) >= 0.7:
            raise ProviderResponseError("The local model could not make out the words.")

        if not transcript:
            if _is_silent(audio_bytes):
                raise NoSpeechDetectedError(SILENT_MIC_MESSAGE)
            raise NoSpeechDetectedError("No speech was detected. Please try speaking again.")

        return {
            "transcript": transcript,
            "language": info.language,
        }
