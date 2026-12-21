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
        body = {"model": active_model, "messages": messages, "max_tokens": max_tokens}
        if "gpt-oss" in active_model:
            # Hidden reasoning counts against both the reply length and the per-minute token limit.
            body["reasoning_effort"] = "low"
        elif "qwen3" in active_model:
            # Free tier allows only 1000 output tokens a minute; thinking text would use them all
            # and cut the JSON reply short, so ask for the answer only.
            body["reasoning_effort"] = "none"
            body["max_tokens"] = min(int(max_tokens), 900)
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            r = await client.post(
                self.URL,
                headers={"Authorization": f"Bearer {api_key}"},
                json=body,
            )
        if r.status_code == 400 and "tool_use_failed" in r.text:
            # The model answered in tool-call form although no tools were offered. Where JSON was asked for, that is the answer.
            answer = (r.json().get("error") or {}).get("failed_generation") or ""
            if answer and any("json" in str(m.get("content") or "").lower() for m in messages):
                return LLMReply(text=answer, tokens_in=0, tokens_out=0, model=active_model)
        if r.status_code != 200:
            detail = r.text[:200]
            if r.status_code == 429:
                # Keep the limit type and wait time, which sit past the 200-char cut.
                full = r.text
                for hint in ("(RPM)", "(TPM)", "(ITPM)", "(OTPM)", "(RPD)", "(TPD)"):
                    if hint in full and hint not in detail:
                        detail += f" {hint}"
                wait_at = full.find("try again in")
                if wait_at >= 0:
                    detail += " " + full[wait_at:wait_at + 30].split(".")[0] + "s"
                elif r.headers.get("retry-after"):
                    detail += f" try again in {r.headers['retry-after']}s"
            raise ProviderError(f"Groq {r.status_code}: {detail}")
        data = r.json()
        usage = data.get("usage", {})
        return LLMReply(
            text=data["choices"][0]["message"]["content"] or "",
            tokens_in=usage.get("prompt_tokens", 0),
            tokens_out=usage.get("completion_tokens", 0),
            model=data.get("model", active_model),
        )
