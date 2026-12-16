import httpx

from app.config import settings
from app.core.exceptions import ProviderError
from app.providers.llm.base import LLMProvider, LLMReply
from app.providers.llm.openai_compatible import resolve_env_secret


class OpenAILLM(LLMProvider):

    BASE_URL = "https://api.openai.com/v1"

    def __init__(
        self,
        *,
        model: str | None = None,
        base_url: str | None = None,
        api_key_env: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        self._explicit_model = model
        self._explicit_base_url = base_url
        self._api_key_env = api_key_env
        self._timeout = float(timeout or 60.0)

    def _resolve_key(self) -> str:
        return resolve_env_secret(self._api_key_env, "OPENAI_API_KEY")

    def _resolve_model(self) -> str:
        return self._explicit_model or settings.OPENAI_MODEL

    def _resolve_base_url(self) -> str:
        return (self._explicit_base_url or self.BASE_URL).strip().rstrip("/")

    async def chat(
        self,
        *,
        messages: list[dict],
        max_tokens: int = 1024,
    ) -> LLMReply:

        api_key = self._resolve_key()
        if not api_key:
            env_name = self._api_key_env or "OPENAI_API_KEY"
            raise ProviderError(f"{env_name} not set")

        active_model = self._resolve_model()
        base = self._resolve_base_url()
        url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"

        payload = {
            "model": active_model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": 0.7,
        }

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(
                    url,
                    headers=headers,
                    json=payload,
                )

        except httpx.TimeoutException as e:
            raise ProviderError(
                f"OpenAI request timed out: {e}"
            ) from e

        except httpx.RequestError as e:
            raise ProviderError(
                f"OpenAI connection error: {e}"
            ) from e

        if response.status_code != 200:
            try:
                error = response.json()
                message = (
                    error.get("error", {})
                    .get("message", response.text)
                )
            except Exception:
                message = response.text

            raise ProviderError(
                f"OpenAI {response.status_code}: {message}"
            )

        try:
            data = response.json()
        except Exception as e:
            raise ProviderError(
                "Invalid JSON returned from OpenAI."
            ) from e

        try:
            text = (
                data["choices"][0]
                ["message"]["content"]
            )
        except (KeyError, IndexError, TypeError):
            raise ProviderError(
                "Unexpected OpenAI response format."
            )

        usage = data.get("usage", {})

        return LLMReply(
            text=text,
            tokens_in=usage.get("prompt_tokens", 0),
            tokens_out=usage.get("completion_tokens", 0),
            model=data.get("model", active_model),
        )

    async def generate_vision(
        self,
        *,
        prompt: str,
        image_base64: str,
        system_prompt: str | None = None,
        max_tokens: int = 1024,
    ) -> LLMReply:
        clean_base64 = image_base64
        mime_type = "image/jpeg"
        if "," in clean_base64:
            header, clean_base64 = clean_base64.split(",", 1)
            lower_header = header.lower()
            if "png" in lower_header:
                mime_type = "image/png"
            elif "webp" in lower_header:
                mime_type = "image/webp"

        image_url = f"data:{mime_type};base64,{clean_base64.strip()}"
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": image_url}},
            ],
        })
        return await self.chat(messages=messages, max_tokens=max_tokens)
