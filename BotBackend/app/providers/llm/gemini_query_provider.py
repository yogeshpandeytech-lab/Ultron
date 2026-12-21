import logging

import httpx

from app.config import settings
from app.providers.llm.base import LLMReply
from app.providers.llm.openai_compatible import resolve_env_secret
from app.core.exceptions import ProviderError

logger = logging.getLogger(__name__)

_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"


class GeminiQueryProvider:
    """
    Fallback / query provider calling the Gemini REST API directly via httpx.
    Reads GEMINI_API_KEY and model name dynamically from live settings/env.
    """

    def __init__(
        self,
        model_name: str | None = None,
        timeout: float = 30.0,
        api_key_env: str | None = None,
    ):
        self._explicit_model_name = model_name
        self._explicit_api_key: str | None = None
        self._api_key_env = api_key_env
        self.timeout = float(timeout or 15.0)

    @property
    def model_name(self) -> str:
        return self._explicit_model_name or settings.GEMINI_FALLBACK_MODEL_NAME

    @model_name.setter
    def model_name(self, value: str | None) -> None:
        self._explicit_model_name = value

    @property
    def api_key(self) -> str:
        if self._explicit_api_key is not None:
            return self._explicit_api_key
        return resolve_env_secret(self._api_key_env, "GEMINI_API_KEY")

    @api_key.setter
    def api_key(self, value: str | None) -> None:
        self._explicit_api_key = value

    async def generate(self, system_prompt: str, user_prompt: str) -> LLMReply:
        key = self.api_key
        if not key:
            env_name = self._api_key_env or "GEMINI_API_KEY"
            raise ProviderError(f"{env_name} not set")

        model = self.model_name
        url = f"{_GEMINI_BASE_URL}/{model}:generateContent"
        payload = {
            "contents": [
                {"role": "user", "parts": [{"text": system_prompt + "\n\n" + user_prompt}]}
            ]
        }
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": key,
        }

        data = {}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                data = response.json()

            text = data["candidates"][0]["content"]["parts"][0]["text"]
            usage = data.get("usageMetadata", {})

            return LLMReply(
                text=text,
                tokens_in=usage.get("promptTokenCount", 0),
                tokens_out=usage.get("candidatesTokenCount", 0),
                model=model,
            )

        except httpx.HTTPStatusError as e:
            logger.warning(f"GeminiQueryProvider HTTP error: {e.response.status_code} {e.response.text}")
            raise ProviderError(f"Gemini query provider failed: {e.response.status_code}") from e

        except httpx.TimeoutException as e:
            logger.warning(f"GeminiQueryProvider timed out: {e}")
            raise ProviderError("Gemini query provider timed out") from e

        except (KeyError, IndexError) as e:
            logger.error(f"GeminiQueryProvider unexpected response shape: {data}")
            raise ProviderError(f"Gemini query provider returned unexpected response shape: {e}") from e

        except Exception as e:
            logger.error(f"GeminiQueryProvider unexpected error: {e}")
            raise ProviderError(f"Gemini query provider unexpected error: {e}") from e

    async def generate_vision(self, user_prompt: str, image_base64: str, system_prompt: str | None = None) -> LLMReply:
        key = self.api_key
        if not key:
            env_name = self._api_key_env or "GEMINI_API_KEY"
            raise ProviderError(f"{env_name} not set")

        model = self.model_name
        clean_base64 = image_base64
        mime_type = "image/jpeg"
        if "," in clean_base64:
            header, clean_base64 = clean_base64.split(",", 1)
            if "png" in header:
                mime_type = "image/png"
            elif "webp" in header:
                mime_type = "image/webp"

        prompt_text = (system_prompt + "\n\n" + user_prompt) if system_prompt else user_prompt
        url = f"{_GEMINI_BASE_URL}/{model}:generateContent"
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt_text},
                        {
                            "inline_data": {
                                "mime_type": mime_type,
                                "data": clean_base64.strip(),
                            }
                        }
                    ]
                }
            ]
        }
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": key,
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                data = response.json()

            text = data["candidates"][0]["content"]["parts"][0]["text"]
            usage = data.get("usageMetadata", {})
            return LLMReply(
                text=text,
                tokens_in=usage.get("promptTokenCount", 0),
                tokens_out=usage.get("candidatesTokenCount", 0),
                model=model,
            )
        except Exception as e:
            logger.error(f"GeminiQueryProvider vision error: {e}")
            raise ProviderError(f"Gemini vision error: {e}") from e
