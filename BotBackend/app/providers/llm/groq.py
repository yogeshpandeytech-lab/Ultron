"""Real Groq adapter (OpenAI-compatible API). Selected with LLM_PROVIDER=groq.
Note extraction shape: choices[0].message.content — different from Anthropic."""
import httpx

from app.config import settings
from app.core.exceptions import ProviderError
from app.providers.llm.base import LLMProvider, LLMReply
from app.providers.llm.openai_compatible import resolve_env_secret


class GroqLLM(LLMProvider):
    URL = "https://api.groq.com/openai/v1/chat/completions"

    def __init__(
        self,
        *,
        model: str | None = None,
        api_key_env: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        self._explicit_model = model
        self._api_key_env = api_key_env
        self._timeout = float(timeout or 60.0)

    def _resolve_key(self) -> str:
        return resolve_env_secret(self._api_key_env, "GROQ_API_KEY")

    def _resolve_model(self) -> str:
        return self._explicit_model or settings.GROQ_MODEL

    async def chat(self, *, messages: list[dict], max_tokens: int = 1024) -> LLMReply:
        api_key = self._resolve_key()
        if not api_key:
            env_name = self._api_key_env or "GROQ_API_KEY"
            raise ProviderError(f"{env_name} not set")
        active_model = self._resolve_model()
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            r = await client.post(
                self.URL,
                headers={"Authorization": f"Bearer {api_key}"},
                json={"model": active_model, "messages": messages, "max_tokens": max_tokens},
            )
        if r.status_code != 200:
            raise ProviderError(f"Groq {r.status_code}: {r.text[:200]}")
        data = r.json()
        usage = data.get("usage", {})
        return LLMReply(
            text=data["choices"][0]["message"]["content"],
            tokens_in=usage.get("prompt_tokens", 0),
            tokens_out=usage.get("completion_tokens", 0),
            model=data.get("model", active_model),
        )
