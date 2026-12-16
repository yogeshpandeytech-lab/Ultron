"""Any-language -> English translation using Groq LLM."""
from collections import OrderedDict
import logging

from app.config import settings
from app.core.exceptions import TranslationError
from app.services.pipeline.query_preprocessing_service import QueryLLMService

logger = logging.getLogger(__name__)

TRANSLATION_SYSTEM_PROMPT = (
    "You are a precise translation engine. "
    "Detect the language of the given text (it may be in any language or script, "
    "including Hindi in Devanagari, romanized Hinglish, or any other language) "
    "and translate it into natural, fluent English. "
    "Preserve the original meaning, tone, and intent exactly — do not add, omit, "
    "or interpret anything. "
    "If the text is already in English, return it unchanged. "
    "Output ONLY the English translation — no explanation, no quotes, no labels, "
    "no extra text of any kind."
)

_translation_cache: OrderedDict[str, str] = OrderedDict()
_MAX_CACHE_SIZE = 1024


class TranslationHelper:
    def __init__(self) -> None:
        self.query_llm = QueryLLMService()

    def load(self) -> None:
        logger.info("Initializing QueryLLMService for translation")
        self.query_llm = QueryLLMService()
        logger.info("Translation service ready")

    @property
    def is_loaded(self) -> bool:
        return self.query_llm is not None

    async def translate(self, text: str) -> str:
        if not self.is_loaded:
            raise TranslationError("Translation client is not initialized")
        clean = (text or "").strip()
        if not clean:
            return text

        cache_key = clean.lower()
        cached = _translation_cache.get(cache_key)
        if cached is not None:
            return cached

        try:
            raw = await self.query_llm.generate(clean, TRANSLATION_SYSTEM_PROMPT)

            if raw is None:
                logger.error(
                    "Translation failed across all providers (Groq + Gemini), "
                    "falling back to original text",
                    extra={"text": text},
                )
                return text

            translated = raw.strip().strip('"').strip("'")
            if not translated:
                logger.warning("Translation returned empty string, falling back to original text", extra={"text": text})
                return text

            logger.debug(
                "Groq translation succeeded",
                extra={"original": text, "translated": translated},
            )
            if len(_translation_cache) >= _MAX_CACHE_SIZE:
                _translation_cache.popitem(last=False)
            _translation_cache[cache_key] = translated
            return translated
        except Exception:
            logger.error(
                "Groq translation failed, falling back to original text",
                extra={"text": text},
                exc_info=True,
            )
            return text


translation_service = TranslationHelper()
