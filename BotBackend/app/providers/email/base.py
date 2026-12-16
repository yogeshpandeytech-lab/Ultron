"""Email provider interface. All email-sending vendors implement this —
same pattern as LLMProvider, Embedder, VectorDB."""
from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class EmailMessage:
    to: str
    subject: str
    html_body: str
    text_body: str          # plain-text fallback — always include, some clients need it
    reply_to: str | None = None


class EmailProvider(ABC):
    @abstractmethod
    async def send(self, message: EmailMessage) -> None:
        """Send one email. Raise ProviderError on failure — never swallow silently."""