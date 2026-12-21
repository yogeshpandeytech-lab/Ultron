import asyncio
import logging

from groq import AsyncGroq
from groq import APIError, APIConnectionError, APITimeoutError, RateLimitError
from app.config import settings

from app.providers.llm.base import LLMReply
from app.providers.llm.openai_compatible import resolve_env_secret
from app.core.exceptions import ProviderError

logger = logging.getLogger(__name__)

TRANSIENT_RETRY_WAIT_SECONDS = settings.TRANSIENT_RETRY_WAIT_SECONDS
MODEL_FALLBACK_CHAIN = settings.MODEL_FALLBACK_CHAIN


class GroqQueryProvider:
    """
    Standalone Groq client for query rewrite / decompose / translate.
    Internally falls back across a chain of Groq models: transient errors
    (timeout/connection/rate-limit) get one short-wait retry on the same
    model, then it steps down to the next model in the chain. Non-transient
    errors skip straight to the next model.
    """

    def __init__(
        self,
        model_chain: list[str] | None = None,
        timeout: float = 30.0,
        api_key_env: str | None = None,
    ):
        self._explicit_model_chain = model_chain
        self._timeout = float(timeout or 30.0)
        self._api_key_env = api_key_env
        self._custom_client = False
        self._cached_api_key = self._resolve_api_key()
        self._client = AsyncGroq(max_retries=0, api_key=self._cached_api_key or "", timeout=self._timeout)

    def _resolve_api_key(self) -> str:
        return resolve_env_secret(self._api_key_env, "GROQ_API_KEY")

    @property
    def model_chain(self) -> list[str]:
        if self._explicit_model_chain is not None:
            return self._explicit_model_chain
        return list(getattr(settings, "MODEL_FALLBACK_CHAIN", MODEL_FALLBACK_CHAIN))

    @model_chain.setter
    def model_chain(self, value: list[str] | None) -> None:
        self._explicit_model_chain = value

    @property
    def client(self):
        if not self._custom_client:
            latest_key = self._resolve_api_key()
            if latest_key != self._cached_api_key:
                self._cached_api_key = latest_key
                self._client = AsyncGroq(max_retries=0, api_key=latest_key or "", timeout=self._timeout)
        return self._client

    @client.setter
    def client(self, value) -> None:
        self._custom_client = True
        self._client = value

    async def generate(self, system_prompt: str, user_prompt: str) -> LLMReply:
        from app.providers.llm.orchestrator import _cooling_down

        last_error: Exception | None = None

        for model_name in self.model_chain:
            if not self._custom_client and _cooling_down(f"groq/{model_name}"):
                last_error = ProviderError(f"{model_name} has used up its quota for now")
                continue
            try:
                return await self._call_with_transient_retry(model_name, system_prompt, user_prompt)
            except ProviderError as e:
                logger.warning(f"Model {model_name} failed, trying next in chain: {e}")
                last_error = e
                continue

        raise ProviderError(f"All Groq models in fallback chain failed. Last error: {last_error}")

    async def _call_with_transient_retry(
        self, model_name: str, system_prompt: str, user_prompt: str
    ) -> LLMReply:
        try:
            return await self._call_model(model_name, system_prompt, user_prompt)

        except ProviderError as e:
            from app.providers.llm.orchestrator import _cooling_down, _note_quota_error

            if not self._custom_client:
                _note_quota_error(f"groq/{model_name}", e)
                if _cooling_down(f"groq/{model_name}"):
                    raise  # asking again at once cannot help
            if str(e).startswith("transient:"):
                wait_sec = float(getattr(settings, "TRANSIENT_RETRY_WAIT_SECONDS", TRANSIENT_RETRY_WAIT_SECONDS))
                logger.info(f"Transient error on {model_name}, retrying after {wait_sec}s")
                await asyncio.sleep(wait_sec)
                return await self._call_model(model_name, system_prompt, user_prompt)
            raise

    async def _call_model(self, model_name: str, system_prompt: str, user_prompt: str) -> LLMReply:
        if not self._custom_client and not self._resolve_api_key():
            env_name = self._api_key_env or "GROQ_API_KEY"
            raise ProviderError(f"fatal:{env_name} not set")

        try:
            completion = await self.client.chat.completions.create(
                model=model_name,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )

            choice = completion.choices[0].message
            usage = completion.usage

            return LLMReply(
                text=choice.content,
                tokens_in=usage.prompt_tokens,
                tokens_out=usage.completion_tokens,
                model=model_name,
            )

        except (APIConnectionError, APITimeoutError, RateLimitError) as e:
            logger.warning(f"Transient error on {model_name}: {e}")
            raise ProviderError(f"transient:{e}") from e

        except APIError as e:
            logger.warning(f"Non-transient error on {model_name}: {e}")
            raise ProviderError(f"fatal:{e}") from e

        except Exception as e:
            logger.error(f"Unexpected error on {model_name}: {e}")
            raise ProviderError(f"fatal:{e}") from e
