"""ChatSession owns the history — history_for_llm() is the ONLY way to build the
LLM messages array, so 'forgot to pass history' cannot happen."""
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.config import settings
from app.core.exceptions import ValidationError


@dataclass
class Message:
    role: str                      # "user" | "assistant"
    content: str
    citations: list[str] = field(default_factory=list)
    tokens: int = 0
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class ChatSession:
    workspace_id: str
    user_id: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    messages: list[Message] = field(default_factory=list)
    tokens_used: int = 0

    def add_user_message(self, content: str) -> None:
        if not content.strip():
            raise ValidationError("Message cannot be empty")
        self.messages.append(Message(role="user", content=content))

    def add_assistant_message(self, content: str, citations: list[str], tokens: int) -> None:
        self.messages.append(Message(role="assistant", content=content,
                                     citations=citations, tokens=tokens))
        self.tokens_used += tokens

    def history_for_llm(self) -> list[dict]:
        recent = self.messages[-settings.MAX_HISTORY_TURNS:]
        return [{"role": m.role, "content": m.content} for m in recent]
