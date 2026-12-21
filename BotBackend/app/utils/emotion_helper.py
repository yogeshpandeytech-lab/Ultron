"""Emotion classification for English text using Groq LLM (context-aware, idiom-safe)."""
from collections import OrderedDict
import json
import logging
import time
from typing import Any

from groq import Groq, APIError, APIConnectionError, APITimeoutError, RateLimitError

from app.config import settings
from app.core.exceptions import EmotionClassificationError

logger = logging.getLogger(__name__)

# Keep the same 7 Ekman-based labels as the previous HF model so downstream
# consumers (dashboards, DB columns, analytics) don't need to change.
EMOTION_LABELS: list[str] = [
    "anger",
    "disgust",
    "fear",
    "joy",
    "neutral",
    "sadness",
    "surprise",
]

EMOTION_SYSTEM_PROMPT = (
    "You are a precise emotion classification engine for English text, used in a "
    "customer-support / chatbot pipeline. Analyze the emotional content of the "
    "given text and score it across exactly these 7 categories: "
    f"{', '.join(EMOTION_LABELS)}.\n\n"
    "Rules:\n"
    "1. Judge the OVERALL intent and tone of the full text, not just the opening "
    "word, punctuation, or a single trigger phrase (e.g. 'Seriously??' at the "
    "start of an angry complaint is still anger, not surprise).\n"
    "2. Interpret idioms, metaphors, and figurative language by their intended "
    "meaning, not literal words (e.g. 'my blood boiled', 'I hit the roof', "
    "'I saw red' are ANGER, not disgust or fear, despite visceral wording).\n"
    "3. Calm, composed, or formally-worded complaints can still express strong "
    "anger or frustration even without exclamation marks or profanity — judge "
    "intent, not just surface intensity markers.\n"
    "4. Phrases like 'I'm done', 'that's enough', 'I'm going elsewhere' in a "
    "complaint context typically signal anger/frustration at poor service, not fear.\n"
    "5. If text is genuinely emotionless/factual (e.g. a how-to question), use neutral.\n\n"
    "Return ONLY a valid JSON object (no markdown fences, no explanation, no extra "
    "text) with this exact structure, scores as floats between 0 and 1, summing to "
    "approximately 1.0:\n"
    '{"anger": <float>, "disgust": <float>, "fear": <float>, "joy": <float>, '
    '"neutral": <float>, "sadness": <float>, "surprise": <float>}'
)

_RETRYABLE_EXCEPTIONS = (APIConnectionError, APITimeoutError, RateLimitError)
_emotion_cache: OrderedDict[str, dict[str, Any]] = OrderedDict()
_MAX_CACHE_SIZE = 1024


class EmotionHelperService:
    def __init__(self) -> None:
        self._classifier = None
        self._client: Groq | None = None
        self._model: str = settings.GROQ_MODEL
        self._max_retries: int = getattr(settings, "GROQ_EMOTION_MAX_RETRIES", 2)
        self._retry_backoff_seconds: float = getattr(settings, "GROQ_EMOTION_RETRY_BACKOFF", 0.5)

    def load(self) -> None:
        if self._client is not None:
            return
        logger.info("Initializing Groq client for emotion classification", extra={"model": self._model})
        try:
            self._client = Groq(max_retries=0, api_key=settings.GROQ_API_KEY)
        except Exception:
            logger.error("Failed to initialize Groq emotion client", exc_info=True)
            raise
        logger.info("Groq emotion classification client ready", extra={"model": self._model})

    @property
    def is_loaded(self) -> bool:
        return self._client is not None

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def classify(self, english_text: str) -> dict[str, Any]:
        if not self.is_loaded:
            self.load()
        if not english_text or not english_text.strip():
            raise EmotionClassificationError("Cannot classify empty text")

        cache_key = english_text.strip().lower()
        cached = _emotion_cache.get(cache_key)
        if cached is not None:
            return cached

        from app.providers.llm.orchestrator import _cooling_down, _note_quota_error

        quota_name = f"groq/{self._model}"
        if _cooling_down(quota_name):
            raise EmotionClassificationError("The emotion model has used up its quota for now")
        last_exc: Exception | None = None

        for attempt in range(1, self._max_retries + 2):  # e.g. retries=2 -> 3 total attempts
            try:
                all_scores = self._call_groq(english_text)
                top_label, top_score = self._pick_top(all_scores)

                logger.debug(
                    "Groq emotion classification succeeded",
                    extra={
                        "attempt": attempt,
                        "top_label": top_label,
                        "top_score": top_score,
                        "all_scores": all_scores,
                    },
                )
                result = {
                    "top": {"label": top_label, "score": top_score},
                    "all_scores": all_scores,
                }
                if len(_emotion_cache) >= _MAX_CACHE_SIZE:
                    _emotion_cache.popitem(last=False)
                _emotion_cache[cache_key] = result
                return result

            except _RETRYABLE_EXCEPTIONS as exc:
                last_exc = exc
                _note_quota_error(quota_name, exc)
                if attempt <= self._max_retries and not _cooling_down(quota_name):
                    wait = self._retry_backoff_seconds * attempt
                    logger.warning(
                        "Groq emotion classification retryable error, retrying",
                        extra={"attempt": attempt, "wait_seconds": wait, "error": str(exc)},
                    )
                    time.sleep(wait)
                    continue
                break

            except (json.JSONDecodeError, ValueError, KeyError) as exc:
                # Malformed model output -- not worth retrying with identical prompt/temp=0,
                # fail fast instead of hammering the API.
                logger.error(
                    "Groq emotion classification returned unparseable output",
                    extra={"text": english_text, "error": str(exc)},
                    exc_info=True,
                )
                raise EmotionClassificationError("Emotion classifier returned an invalid response") from exc

            except APIError as exc:
                last_exc = exc
                logger.error(
                    "Groq emotion classification API error",
                    extra={"text": english_text, "error": str(exc)},
                    exc_info=True,
                )
                break

            except Exception as exc:
                last_exc = exc
                logger.error(
                    "Groq emotion classification failed unexpectedly",
                    extra={"text": english_text},
                    exc_info=True,
                )
                break

        raise EmotionClassificationError("Emotion classification failed") from last_exc

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #
    def _call_groq(self, english_text: str) -> dict[str, float]:
        response = self._client.chat.completions.create(
            model=self._model,
            messages=[
                {"role": "system", "content": EMOTION_SYSTEM_PROMPT},
                {"role": "user", "content": english_text},
            ],
            temperature=0,
            max_tokens=2048,
            response_format={"type": "json_object"},
        )

        choice = response.choices[0]
        raw = (choice.message.content or "").strip()

        if not raw:
            finish_reason = getattr(choice, "finish_reason", "unknown")
            raise ValueError(f"Empty content from Groq (finish_reason={finish_reason})")

        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError(f"Expected JSON object, got {type(parsed).__name__}")

        return self._normalize_scores(parsed)

    def _normalize_scores(self, raw_scores: dict[str, Any]) -> dict[str, float]:
        """Ensure every expected label is present, values are floats clamped to [0,1],
        and missing/unexpected keys don't break downstream consumers."""
        normalized: dict[str, float] = {}
        for label in EMOTION_LABELS:
            value = raw_scores.get(label, 0.0)
            try:
                score = float(value)
            except (TypeError, ValueError):
                score = 0.0
            normalized[label] = max(0.0, min(1.0, score))

        total = sum(normalized.values())
        if total <= 0:
            # Degenerate response (all zeros) -- treat as neutral rather than raising,
            # so a single bad generation doesn't take down the whole request.
            logger.warning("Groq emotion scores summed to 0, defaulting to neutral", extra={"raw": raw_scores})
            normalized = {label: 0.0 for label in EMOTION_LABELS}
            normalized["neutral"] = 1.0
        elif abs(total - 1.0) > 0.05:
            # Re-normalize so scores are a proper distribution even if the model
            # didn't sum exactly to 1.0.
            normalized = {label: score / total for label, score in normalized.items()}

        return normalized

    @staticmethod
    def _pick_top(all_scores: dict[str, float]) -> tuple[str, float]:
        top_label = max(all_scores, key=lambda label: all_scores[label])
        return top_label, all_scores[top_label]


emotion_helper_service = EmotionHelperService()
