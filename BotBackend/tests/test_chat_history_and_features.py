import asyncio
import os
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

os.environ["DEBUG"] = "false"

from app.schemas.chat import ChatHistoryResponse, ChatMessageDetail, TurnResponse, RetrievedChunk
from app.repository.sql.chat_repo import ChatRepository
from app.services.routes.chat_service import ChatService


@pytest.mark.asyncio
async def test_chat_history_response_schema():
    items = [
        ChatMessageDetail(
            id=1,
            user_id=10,
            msg="Hello NEXUS",
            sender_chatRole_id=1,
            receiver_chatRole_id=2,
            sended_at="2026-10-19T01:00:00",
        ),
        ChatMessageDetail(
            id=2,
            user_id=10,
            msg="Online and ready.",
            sender_chatRole_id=2,
            receiver_chatRole_id=1,
            sended_at="2026-10-19T01:00:02",
        ),
    ]
    resp = ChatHistoryResponse(
        total=2,
        page=1,
        page_size=30,
        total_pages=1,
        items=items,
    )
    assert resp.total == 2
    assert resp.page == 1
    assert len(resp.items) == 2
    assert resp.items[0].sender_chatRole_id == 1
    assert resp.items[1].sender_chatRole_id == 2


@pytest.mark.asyncio
async def test_chat_service_persists_sql_turn_and_supports_web_search():
    mock_pipeline = MagicMock()
    mock_pipeline.process_query = AsyncMock(return_value={
        "category": "OutOfDomain",
        "translated_query": "What is the latest quantum computer milestone?",
    })
    mock_chat_repo = MagicMock()
    mock_chat_repo.save_chat_turn = AsyncMock()
    mock_email_repo = MagicMock()
    mock_client_repo = MagicMock()
    mock_features = MagicMock()

    with patch("app.services.routes.chat_service.QdrantRepository"):
        service = ChatService(
            classifier_pipeline=mock_pipeline,
            chat_repo=mock_chat_repo,
            email_repo=mock_email_repo,
            client_repo=mock_client_repo,
            features_service=mock_features,
        )

    # Mock web search provider
    service.web_search = MagicMock()
    service.web_search.search = AsyncMock(return_value={
        "query": "What is the latest quantum computer milestone?",
        "summary": "Quantum supremacy achieved with 1000 logical qubits.",
        "results": [
            {"title": "Quantum Leap 2026", "url": "https://example.com/quantum", "snippet": "A breakthrough in quantum error correction."},
        ],
        "media": {
            "images": [{"title": "Quantum Chip", "image": "https://example.com/chip.png", "url": "https://example.com"}],
            "videos": [{"title": "Quantum Keynote", "url": "https://youtube.com/watch?v=123"}],
        },
    })

    service.redis_repo = MagicMock()
    service.redis_repo.get_history = AsyncMock(return_value=[])
    service.redis_repo.get_summary = AsyncMock(return_value=None)
    service.redis_repo.add_turns = AsyncMock()
    service.redis_repo.get_turn_count = AsyncMock(return_value=1)

    service.retrieval = MagicMock()
    service.retrieval.retrieve = AsyncMock(return_value=[])

    service.answer_service = MagicMock()
    service.answer_service.generate_answer = AsyncMock(return_value={
        "answer": "Quantum supremacy was achieved using 1000 logical qubits.",
        "lead": None,
    })

    mock_db = MagicMock()
    with patch("app.services.routes.chat_service.ChatRepository") as mock_repo_cls, \
         patch("app.db.session.SessionMaker") as mock_session_maker:
        mock_saved_repo = AsyncMock()
        mock_repo_cls.return_value = mock_saved_repo
        mock_session_ctx = AsyncMock()
        mock_session_maker.return_value = mock_session_ctx
        mock_session_ctx.__aenter__.return_value = AsyncMock()

        result = await service.handle_message(
            user_id="42",
            query="What is the latest quantum computer milestone?",
            db=mock_db,
        )

        assert isinstance(result, TurnResponse)
        assert "Quantum supremacy" in result.answer
        assert result.media is not None
        assert len(result.media["images"]) == 1
        # Allow background decoupled SessionMaker persist task to complete
        await asyncio.sleep(0.1)
        # Verify SQL chat turn was saved via decoupled SessionMaker ChatRepository
        mock_saved_repo.save_chat_turn.assert_awaited_once_with(
            42,
            "What is the latest quantum computer milestone?",
            "Quantum supremacy was achieved using 1000 logical qubits.",
        )

