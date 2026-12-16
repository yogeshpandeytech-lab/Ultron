from collections import OrderedDict
from dataclasses import dataclass
import threading
from detoxify import Detoxify

_detoxify_lock = threading.Lock()
_detoxify_models: dict[str, Detoxify] = {}
_abuse_cache: OrderedDict[str, "AbuseDetectionResult"] = OrderedDict()
_MAX_CACHE_SIZE = 1024


def get_detoxify_model(model_name: str = "original") -> Detoxify:
    """Singleton getter for Detoxify model to avoid reloading neural network weights on every request."""
    if model_name not in _detoxify_models:
        with _detoxify_lock:
            if model_name not in _detoxify_models:
                _detoxify_models[model_name] = Detoxify(model_name)
    return _detoxify_models[model_name]


@dataclass(slots=True)
class AbuseDetectionResult:
    """
    Response returned by the abuse detection model.
    """

    is_safe: bool
    detected_category: str
    detected_score: float
    categories: dict[str, float]


class AbuseDetectionModel:
    """
    Generic abuse detection model.

    Loads the Detoxify model once as a singleton and predicts
    abuse categories for incoming user queries with in-memory caching.
    """

    def __init__(
        self,
        model_name: str = "original",
        threshold: float = 0.50,
    ):
        self.threshold = threshold
        self.model_name = model_name
        self.model = get_detoxify_model(model_name)

    def predict(self, query: str) -> AbuseDetectionResult:
        """
        Detect abusive content in a user query with thread-safe in-memory caching.

        Args:
            query: User input.

        Returns:
            AbuseDetectionResult
        """
        normalized_query = (query or "").strip().lower()
        if not normalized_query:
            return AbuseDetectionResult(
                is_safe=True,
                detected_category="none",
                detected_score=0.0,
                categories={},
            )

        cache_key = f"{self.model_name}:{self.threshold}:{normalized_query}"
        cached = _abuse_cache.get(cache_key)
        if cached is not None:
            return cached

        predictions = self.model.predict(query)

        categories = {
            category: float(score)
            for category, score in predictions.items()
        }

        # Highest scoring category
        detected_category = max(
            categories,
            key=categories.get,
        )

        detected_score = categories[detected_category]

        result = AbuseDetectionResult(
            is_safe=detected_score < self.threshold,
            detected_category=detected_category,
            detected_score=detected_score,
            categories=categories,
        )

        if len(_abuse_cache) >= _MAX_CACHE_SIZE:
            _abuse_cache.popitem(last=False)
        _abuse_cache[cache_key] = result

        return result
