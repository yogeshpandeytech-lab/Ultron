from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class SendMessageRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=255)
    conversation_id: str = Field(default="", min_length=0, max_length=255, alias="uuid")
    query: str = Field(min_length=1, max_length=4000)
    image_base64: str | None = Field(default=None)

    model_config = ConfigDict(populate_by_name=True)

class RetrievedChunk(BaseModel):
    chunk_id: str
    doc_id: str | None = None
    chunk_serial_no: int | None = None
    text: str | None = None
    page_start: int | None = None
    page_end: int | None = None
    word_count: int | None = None
    score: float | None = None


class TurnResponse(BaseModel):
    query: str | None = None
    translated_query: str | None = None
    rewritten_query: list[str] | str | None = None
    answer: str | None = None
    chunks: list[RetrievedChunk] | None = None
    media: dict[str, Any] | None = None
    masking_note: str | None = None


class ChatWebSocketEvent(BaseModel):
    """Single event envelope used by the real-time chat WebSocket.

    `status` events describe pipeline progress, `result` carries the same
    TurnResponse returned by the HTTP chat endpoint, and `error` reports a
    safe client-facing failure. The desktop client can use `message` directly
    for a Jarvis-style spoken or visible status update.
    """

    type: Literal["status", "result", "error"]
    success: bool
    status: Literal["processing", "completed", "failed"]
    step: str
    message: str
    data: TurnResponse | None = None
    error_code: str | None = None
    errors: Any | None = None

class ChatMessageDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    msg: str
    sender_chatRole_id: int
    receiver_chatRole_id: int
    sended_at: datetime


class ChatHistoryResponse(BaseModel):
    total: int
    page: int
    page_size: int
    total_pages: int
    items: list[ChatMessageDetail]
