from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class LLMReply:
    text: str
    tokens_in: int
    tokens_out: int
    model: str


class LLMProvider(ABC):
    @abstractmethod
    async def chat(self, *, messages: list[dict], max_tokens: int = 1024) -> LLMReply: ...
