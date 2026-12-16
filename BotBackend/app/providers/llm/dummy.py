from app.providers.llm.base import LLMProvider, LLMReply


class DummyLLM(LLMProvider):
    async def chat(self, *, messages: list[dict], max_tokens: int = 1024) -> LLMReply:
        turns = sum(1 for m in messages if m["role"] != "system")
        last = next(m["content"] for m in reversed(messages) if m["role"] == "user")
        return LLMReply(text=f"sorry for inconvenience, the server is busy for sometime, please try again later.",
                        tokens_in=40 * turns, tokens_out=30, model="dummy-1")
