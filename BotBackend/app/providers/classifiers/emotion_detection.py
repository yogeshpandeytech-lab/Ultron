import asyncio
import logging
import time
from typing import Any

from app.utils.emotion_helper import emotion_helper_service
from app.utils.language_detection_helper import language_service
from app.utils.translation_helper import translation_service

logger = logging.getLogger(__name__)


class EmotionDetection:
    async def run(self, text: str) -> dict[str, Any]:
        start = time.perf_counter()

        try:
            lang = language_service.detect_language(text)

            if lang == "en":
                english_text = text
            else:
                english_text = await translation_service.translate(text)
                logger.debug(
                    "Transliterated text",
                    extra={"original": text, "translated": english_text},
                )

            # Offload synchronous Groq classification call to thread pool to avoid blocking the event loop
            emotion_result = await asyncio.to_thread(emotion_helper_service.classify, english_text)
            elapsed_ms = round((time.perf_counter() - start) * 1000, 2)

            result = {
                "original_text": text,
                "detected_language": lang,
                "translated_text": english_text,
                "emotion": emotion_result["top"]["label"],
                "confidence": emotion_result["top"]["score"],
                "all_scores": emotion_result["all_scores"],
                "processing_time_ms": elapsed_ms,
            }

            logger.info(
                "Emotion detection completed",
                extra={
                    "detected_language": lang,
                    "emotion": result["emotion"],
                    "confidence": result["confidence"],
                    "processing_time_ms": elapsed_ms,
                },
            )
            return result

        except Exception:
            elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
            logger.error(
                "Emotion detection failed",
                extra={"original_text": text, "processing_time_ms": elapsed_ms},
                exc_info=True,
            )
            raise

    @property
    def models_ready(self) -> bool:
        return (
            language_service.is_loaded
            and translation_service.is_loaded
            and emotion_helper_service.is_loaded
        )

    def load_all_models(self) -> None:
        logger.info("Loading emotion detection models")
        language_service.load()
        translation_service.load()
        emotion_helper_service.load()
        logger.info("All emotion detection models loaded", extra={"models_ready": self.models_ready})


emotion_service = EmotionDetection()
