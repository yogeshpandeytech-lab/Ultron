"""Language detection — Devanagari script check (objective fact) + fastText model."""

from collections import OrderedDict
import logging
import threading

import fasttext

from app.config import settings

logger = logging.getLogger(__name__)

# Devanagari Unicode block range
_DEVANAGARI_START = "\u0900"
_DEVANAGARI_END = "\u097F"

_lang_cache: OrderedDict[str, str] = OrderedDict()
_MAX_CACHE_SIZE = 1024
_load_lock = threading.Lock()


class LanguageDetectionHelper:
    """Stateless service — detects language of input text using fastText model and Devanagari script check."""

    def __init__(self) -> None:
        self._model: fasttext.FastText._FastText | None = None

    def load(self) -> None:
        if self._model is not None:
            return
        with _load_lock:
            if self._model is not None:
                return
            self._model = fasttext.load_model(settings.FASTTEXT_MODEL_PATH)
            logger.info(
                "fastText model loaded successfully",
                extra={"model_path": settings.FASTTEXT_MODEL_PATH},
            )

    @property
    def is_loaded(self) -> bool:
        if self._model is None:
            self.load()
        return self._model is not None

    @staticmethod
    def _contains_devanagari(text: str) -> bool:
        return any(_DEVANAGARI_START <= char <= _DEVANAGARI_END for char in text)

    def detect_language(self, text: str) -> str:
        if not text or not text.strip():
            return "unknown"

        cleaned_text = text.replace("\n", " ").strip()
        cache_key = cleaned_text.lower()
        cached = _lang_cache.get(cache_key)
        if cached is not None:
            return cached

        if self._contains_devanagari(cleaned_text):
            logger.debug("Devanagari script detected directly")
            res = "hi"
            if len(_lang_cache) >= _MAX_CACHE_SIZE:
                _lang_cache.popitem(last=False)
            _lang_cache[cache_key] = res
            return res

        if not self.is_loaded:
            logger.warning("fastText model not loaded, returning 'unknown'")
            return "unknown"

        try:
            labels, probs = self._model.predict(cleaned_text, k=1)
            lang = labels[0].replace("__label__", "")
            confidence = float(probs[0])

            if confidence < settings.LANGUAGE_DETECTION_MIN_CONFIDENCE:
                logger.debug(
                    "fastText confidence too low, marking unknown",
                    extra={"predicted_lang": lang, "confidence": confidence},
                )
                res = "unknown"
            else:
                logger.debug(
                    "Language detected via fastText model",
                    extra={"predicted_lang": lang, "confidence": confidence},
                )
                res = lang

            if len(_lang_cache) >= _MAX_CACHE_SIZE:
                _lang_cache.popitem(last=False)
            _lang_cache[cache_key] = res
            return res
        except Exception:
            logger.error(
                "fastText could not determine language, marking unknown",
                extra={"text": text},
                exc_info=True,
            )
            return "unknown"


language_service = LanguageDetectionHelper()
