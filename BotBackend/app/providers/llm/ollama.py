"""Ollama Local LLM adapter (100% free & local). Selected with LLM_PROVIDER=ollama."""
import logging
import httpx

from app.config import settings
from app.core.exceptions import ProviderError
from app.providers.llm.base import LLMProvider, LLMReply

logger = logging.getLogger(__name__)


class OllamaLLM(LLMProvider):
    """
    Local Ollama LLM provider.
    Connects to the local Ollama daemon on http://127.0.0.1:11434.
    100% free, private, offline execution.
    """

    def __init__(
        self,
        model: str | None = None,
        host: str | None = None,
        vision_model: str | None = None,
        timeout: float | None = None,
    ):
        self._explicit_host = host
        self._explicit_model = model
        self._explicit_vision_model = vision_model
        self._explicit_timeout = timeout

    @property
    def host(self) -> str:
        if self._explicit_host:
            return self._explicit_host.rstrip("/")
        default_url = "http://127.0.0.1:11434"
        base = (getattr(settings, "OLLAMA_BASE_URL", "") or "").strip()
        h = (getattr(settings, "OLLAMA_HOST", "") or "").strip()
        if base and base != default_url:
            return base.rstrip("/")
        return (h or base or default_url).rstrip("/")

    @host.setter
    def host(self, value: str | None) -> None:
        self._explicit_host = value

    @property
    def model(self) -> str:
        return self._explicit_model or getattr(settings, "OLLAMA_MODEL", "llama3.2")

    @model.setter
    def model(self, value: str | None) -> None:
        self._explicit_model = value

    @property
    def vision_model(self) -> str:
        return self._explicit_vision_model or getattr(settings, "OLLAMA_VISION_MODEL", "moondream")

    @vision_model.setter
    def vision_model(self, value: str | None) -> None:
        self._explicit_vision_model = value

    @property
    def keep_alive(self) -> str:
        return getattr(settings, "OLLAMA_KEEP_ALIVE", "30m")

    def _keep_alive_for(self, model: str) -> str:
        """Picture models take 8 GB and more, so they leave the memory soon after the job."""
        return "2m" if "-vl" in model.lower() else self.keep_alive

    async def chat(self, *, messages: list[dict], max_tokens: int = 1024) -> LLMReply:
        active_model = self.model
        url = f"{self.host}/api/chat"
        payload = {
            "model": active_model,
            "messages": messages,
            "stream": False,
            "keep_alive": self._keep_alive_for(active_model),
            "options": {
                "num_predict": max_tokens,
                # Ollama's default 2048-token window cuts ULTRON's ~8k-token planner prompt in half.
                "num_ctx": int(getattr(settings, "OLLAMA_NUM_CTX", 16384) or 16384),
            },
        }
        http_timeout = float(self._explicit_timeout or 120)
        try:
            async with httpx.AsyncClient(timeout=http_timeout) as client:
                r = await client.post(url, json=payload)
        except Exception as exc:
            raise ProviderError(f"Ollama local connection failed: {exc}") from exc

        if r.status_code != 200:
            raise ProviderError(f"Ollama returned {r.status_code}: {r.text[:200]}")

        data = r.json()
        content = data.get("message", {}).get("content", "")
        tokens_in = data.get("prompt_eval_count", 0)
        tokens_out = data.get("eval_count", 0)

        return LLMReply(
            text=content,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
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
        """
        Executes local multi-modal vision inference via Ollama (default: moondream).
        100% free, private, offline execution.
        """
        active_vision_model = self.vision_model
        url = f"{self.host}/api/chat"
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})

        clean_b64 = image_base64
        if "," in clean_b64:
            clean_b64 = clean_b64.split(",", 1)[1]

        messages.append({
            "role": "user",
            "content": prompt,
            "images": [clean_b64.strip()],
        })

        payload = {
            "model": active_vision_model,
            "messages": messages,
            "stream": False,
            "keep_alive": self._keep_alive_for(active_vision_model),
            "options": {
                "num_predict": max_tokens,
            },
        }
        http_timeout = float(self._explicit_timeout or 120)
        try:
            async with httpx.AsyncClient(timeout=http_timeout) as client:
                r = await client.post(url, json=payload)
        except Exception as exc:
            raise ProviderError(f"Ollama vision local connection failed: {exc}") from exc

        if r.status_code != 200:
            raise ProviderError(f"Ollama vision returned {r.status_code}: {r.text[:200]}")

        data = r.json()
        content = data.get("message", {}).get("content", "")
        tokens_in = data.get("prompt_eval_count", 0)
        tokens_out = data.get("eval_count", 0)

        return LLMReply(
            text=content,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            model=data.get("model", active_vision_model),
        )
