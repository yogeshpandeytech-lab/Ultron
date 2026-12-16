from app.config import settings
from app.providers.llm.base import LLMProvider
from app.providers.llm.dummy import DummyLLM
from app.providers.llm.gemini import GeminiLLM
from app.providers.llm.groq import GroqLLM
from app.providers.llm.ollama import OllamaLLM
from app.providers.llm.openAi import OpenAILLM
from app.providers.llm.openai_compatible import OpenAICompatibleLLM


class LLMFactory:

    _providers = {
        "ollama": OllamaLLM,
        "groq": GroqLLM,
        "gemini": GeminiLLM,
        "openai": OpenAILLM,
        "dummy": DummyLLM,
    }

    _extended_providers = {
        **_providers,
        "openai_compatible": OpenAICompatibleLLM,
        "freeLLMModels": OpenAICompatibleLLM,
        "freellmmodels": OpenAICompatibleLLM,
    }

    @classmethod
    def getLLMProviderName(cls, provider_name: str) -> LLMProvider:
        provider = cls._extended_providers.get(provider_name) or cls._extended_providers.get(provider_name.lower())

        if provider is None:
            raise ValueError(f"Unknown provider: {provider_name}")

        if provider_name.lower() == "freellmmodels":
            return provider(
                model=getattr(settings, "FREE_LLM_MODELS_MODEL", "auto"),
                base_url=getattr(settings, "FREE_LLM_MODELS_BASE_URL", "http://127.0.0.1:31415/v1"),
                api_key_env="FREE_LLM_MODELS_API_KEY",
            )
        return provider()

    @classmethod
    def create_provider(
        cls,
        provider_name: str,
        *,
        model: str | None = None,
        base_url: str | None = None,
        api_key_env: str | None = None,
        timeout: float | None = None,
    ) -> LLMProvider:
        """Instantiate an LLM provider with optional per-chain-entry overrides."""
        provider_cls = cls._extended_providers.get(provider_name) or cls._extended_providers.get(provider_name.lower())
        if provider_cls is None:
            raise ValueError(f"Unknown provider: {provider_name}")

        norm = provider_name.lower()
        if norm == "dummy":
            return provider_cls()
        if norm == "ollama":
            return provider_cls(model=model, host=base_url, timeout=timeout)
        if norm in {"groq", "gemini"}:
            return provider_cls(model=model, api_key_env=api_key_env, timeout=timeout or 60.0)
        if norm == "freellmmodels":
            resolved_url = (base_url or getattr(settings, "FREE_LLM_MODELS_BASE_URL", "") or "http://127.0.0.1:31415/v1").strip().rstrip("/")
            if resolved_url and not resolved_url.endswith("/v1") and "/v1/" not in resolved_url:
                resolved_url = f"{resolved_url}/v1"
            return provider_cls(
                model=model or getattr(settings, "FREE_LLM_MODELS_MODEL", "auto"),
                base_url=resolved_url,
                api_key_env=api_key_env or "FREE_LLM_MODELS_API_KEY",
                timeout=timeout or 60.0,
            )
        if norm in {"openai", "openai_compatible"}:
            return provider_cls(
                model=model,
                base_url=base_url,
                api_key_env=api_key_env,
                timeout=timeout or 60.0,
            )
        return provider_cls()

    @classmethod
    def available(cls) -> list[str]:
        return list(cls._providers.keys())

    @classmethod
    def default_order(cls) -> list[str]:
        providers = cls.available()

        if settings.LLM_PROVIDER in providers:
            providers.remove(settings.LLM_PROVIDER)
            providers.insert(0, settings.LLM_PROVIDER)

        return providers
