from __future__ import annotations

import asyncio
import io
import logging
import re
import wave
from threading import Lock

import numpy as np

from app.config import settings
from app.core.exceptions import ProviderError, ProviderResponseError
from app.core.sanitizer import mask_secrets

logger = logging.getLogger(__name__)


class KokoroTTSProvider:
    SAMPLE_RATE = 24000

    def __init__(self) -> None:
        self._pipelines: dict[str, object] = {}
        self._model = None
        self._pipeline_lock = Lock()
        self._synthesis_lock = Lock()

    async def generate_speech(self, text: str, language: str | None = None) -> bytes:
        text, _ = mask_secrets(text)
        if not text.strip():
            raise ProviderResponseError("There is no response text to speak.")
        return await asyncio.to_thread(self._synthesize_sync, text, language)

    def _synthesize_sync(self, text: str, language: str | None) -> bytes:
        lang_code = "h" if language == "hi" or re.search(r"[\u0900-\u097f]", text) else "a"
        pipeline = self._get_pipeline(lang_code)
        if lang_code == "h":
            text = re.sub(r"(?<=[.!?।])\s+", "\n", text.strip())
        voice = (
            settings.VOICE_TTS_HINDI_VOICE
            if lang_code == "h"
            else settings.VOICE_TTS_ENGLISH_VOICE
        )

        try:
            with self._synthesis_lock:
                chunks = [
                    np.asarray(audio.detach().cpu().numpy() if hasattr(audio, "detach") else audio)
                    for _, _, audio in pipeline(text, voice=voice)
                ]
            if not chunks:
                raise ProviderResponseError("The local voice returned no audio.")

            samples = np.concatenate(chunks)
            pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
            output = io.BytesIO()
            with wave.open(output, "wb") as audio_file:
                audio_file.setnchannels(1)
                audio_file.setsampwidth(2)
                audio_file.setframerate(self.SAMPLE_RATE)
                audio_file.writeframes(pcm)
            return output.getvalue()
        except ProviderResponseError:
            raise
        except Exception as exc:
            logger.exception("Local Kokoro speech synthesis failed.")
            raise ProviderResponseError(
                "The local voice could not synthesize the response."
            ) from exc

    def _get_pipeline(self, lang_code: str):
        with self._pipeline_lock:
            if lang_code not in self._pipelines:
                try:
                    from kokoro import KPipeline
                except ImportError as exc:
                    logger.exception("Local Kokoro dependency is not installed.")
                    raise ProviderError(
                        "Local voice synthesis is not installed on the backend."
                    ) from exc

                try:
                    if lang_code in {"a", "b"}:
                        import importlib.util

                        # find_spec, not spacy.util.is_package: a model installed from its wheel file has no
                        # pip name spaCy recognises, and Kokoro then refused a model that loads fine.
                        if importlib.util.find_spec("en_core_web_sm") is None:
                            raise ProviderError(
                                "Kokoro requires spacy model 'en_core_web_sm' (falling back to next TTS engine)."
                            )
                    model = self._model if self._model is not None else True
                    pipeline = KPipeline(
                        lang_code=lang_code,
                        repo_id="hexgrad/Kokoro-82M",
                        model=model,
                    )
                    if self._model is None:
                        self._model = pipeline.model
                    self._pipelines[lang_code] = pipeline
                except (Exception, SystemExit) as exc:
                    logger.exception(
                        "Could not load local Kokoro model",
                        extra={"language": lang_code},
                    )
                    raise ProviderError(
                        f"The local voice synthesis model could not be loaded: {exc}"
                    ) from exc
            return self._pipelines[lang_code]
