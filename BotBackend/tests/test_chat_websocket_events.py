import os

import pytest

# The local .env currently has DEBUG=release, while Settings requires a bool.
# Set a process-local test override before importing modules that instantiate
# settings; this never writes to .env.
os.environ["DEBUG"] = "false"

from app.schemas.chat import ChatWebSocketEvent
from app.schemas.chat import SendMessageRequest
from app.communication.websocket_manager import WebSocketManager
from app.services.routes.chat_service import ChatService


def test_websocket_event_uses_the_common_envelope():
    event = ChatWebSocketEvent(
        type="status",
        success=True,
        status="processing",
        step="retrieval",
        message="Searching the knowledge base.",
    )

    assert event.model_dump(mode="json") == {
        "type": "status",
        "success": True,
        "status": "processing",
        "step": "retrieval",
        "message": "Searching the knowledge base.",
        "data": None,
        "error_code": None,
        "errors": None,
    }


def test_chat_request_accepts_documented_uuid_alias():
    payload = SendMessageRequest(
        user_id="user-1",
        uuid="conversation-1",
        query="hello",
    )

    assert payload.conversation_id == "conversation-1"


@pytest.mark.asyncio
async def test_connection_manager_registration_is_idempotent_on_disconnect():
    class Socket:
        async def accept(self):
            pass

    manager = WebSocketManager()
    socket = Socket()
    connection = await manager.connect(socket, user_id="user-1", channel="chat")

    assert manager.count(channel="chat") == 1
    manager.disconnect(connection)
    manager.disconnect(connection)
    assert manager.count() == 0


@pytest.mark.asyncio
async def test_chat_status_callback_is_optional_and_non_disruptive():
    service = object.__new__(ChatService)
    received = []

    async def callback(step: str, message: str) -> None:
        received.append((step, message))

    await service._emit_status(callback, "retrieval", "Searching the knowledge base.")
    await service._emit_status(None, "ignored", "This should not be emitted.")
    assert received == [("retrieval", "Searching the knowledge base.")]
