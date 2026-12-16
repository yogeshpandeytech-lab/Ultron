import httpx
from app.providers.llm.geminiCacheManager import GeminiCacheManager
from app.config import settings
from app.core.exceptions import ProviderError
from app.providers.llm.base import LLMProvider, LLMReply
from app.providers.llm.openai_compatible import resolve_env_secret


class GeminiLLM(LLMProvider):

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
    MIN_CACHE_TOKENS = 1024  # Gemini's hard minimum for cachedContent

    def __init__(
        self,
        *,
        model: str | None = None,
        api_key_env: str | None = None,
        timeout: float = 60.0,
    ):
        self._explicit_model = model
        self._api_key_env = api_key_env
        self._timeout = float(timeout or 60.0)
        self.cache_manager = GeminiCacheManager()

    def _resolve_key(self) -> str:
        return resolve_env_secret(self._api_key_env, "GEMINI_API_KEY")

    def _resolve_model(self) -> str:
        return self._explicit_model or settings.GEMINI_MODEL

    async def chat(
        self,
        *,
        messages: list[dict],
        max_tokens: int = 1024,
    ) -> LLMReply:

        api_key = self._resolve_key()
        if not api_key:
            env_name = self._api_key_env or "GEMINI_API_KEY"
            raise ProviderError(f"{env_name} not set")

        active_model = self._resolve_model()
        url = (
            f"{self.BASE_URL}/models/"
            f"{active_model}:generateContent"
            f"?key={api_key}"
        )

        cache_id = None
        try:
            # Keep cache manager aligned with dynamically reloaded model/key
            self.cache_manager.MODEL = active_model
            self.cache_manager.gemini_api_key = api_key
            prepared = await self.cache_manager.prepare_request(messages)
            prepared_messages = prepared.messages
            cache_id = prepared.cache_id
        except Exception as e:
            # Cache creation failed or Redis unavailable (e.g. content too small, <1024 tokens).
            # Fall back to a plain, uncached request instead of failing the whole call.
            prepared_messages = messages

        contents = []
        pending_context = None

        for message in prepared_messages:
            role = message["role"]
            content = message["content"]

            if role == "system":
                pending_context = (
                    f"{pending_context}\n\n{content}" if pending_context else content
                )
                continue

            if role == "user" and pending_context:
                content = f"{pending_context}\n\n{content}"
                pending_context = None

            gemini_role = "model" if role == "assistant" else "user"

            contents.append({
                "role": gemini_role,
                "parts": [{"text": content}],
            })

        if not contents:
            raise ProviderError("No messages to send.")

        payload = {
            "contents": contents,
            "generationConfig": {
                "maxOutputTokens": max_tokens,
                "temperature": 0.7,
            },
        }

        if cache_id:
            payload["cachedContent"] = cache_id

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(url, json=payload)

        except httpx.TimeoutException as e:
            raise ProviderError(f"Gemini request timed out: {e}") from e

        except httpx.RequestError as e:
            raise ProviderError(f"Gemini connection error: {e!r} ({type(e).__name__})") from e

        if response.status_code != 200:
            try:
                error = response.json()
                message = error.get("error", {}).get("message", response.text)
            except Exception:
                message = response.text

            raise ProviderError(f"Gemini {response.status_code}: {message}")

        try:
            data = response.json()
        except Exception as e:
            raise ProviderError("Invalid JSON returned from Gemini.") from e

        candidates = data.get("candidates")
        if not candidates:
            raise ProviderError("Gemini returned no candidates.")

        try:
            text = candidates[0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError("Unexpected Gemini response format.")

        usage = data.get("usageMetadata", {})

        return LLMReply(
            text=text,
            tokens_in=usage.get("promptTokenCount", 0),
            tokens_out=usage.get("candidatesTokenCount", 0),
            model=active_model,
        )
