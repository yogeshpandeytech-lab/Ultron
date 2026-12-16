import pytest

from app.providers.embeddings.dummy import DummyEmbedder
from app.providers.llm.dummy import DummyLLM
from app.providers.vectordb.memory import MemoryVectorDB
from app.services.chat_service import ChatService
from app.services.retrieval_service import RetrievalService
from app.repository.memory import DocumentStore, SessionStore
from app.services.document_service import DocumentService
from app.core.exceptions import NotFoundError, ValidationError


@pytest.fixture
def services():
    retrieval = RetrievalService(DummyEmbedder(), MemoryVectorDB())
    chat = ChatService(SessionStore(), retrieval, DummyLLM())
    docs = DocumentService(DocumentStore(), retrieval)
    return chat, docs


async def test_full_rag_turn_includes_history(services):
    chat, docs = services
    await docs.ingest_text(workspace_id="w1", name="faq", text="Support hours are 9am to 7pm IST.")
    s = await chat.start_session(workspace_id="w1", user_id="v1")
    t1 = await chat.send_message(workspace_id="w1", session_id=s.id, content="support hours?")
    assert t1.citations
    t2 = await chat.send_message(workspace_id="w1", session_id=s.id, content="and refunds?")
    assert "history turns: 3" in t2.answer      # proves history reached the LLM


async def test_workspace_isolation(services):
    chat, _ = services
    s = await chat.start_session(workspace_id="w1", user_id="v1")
    with pytest.raises(NotFoundError):
        await chat.send_message(workspace_id="OTHER", session_id=s.id, content="hi")


async def test_empty_message_rejected(services):
    chat, _ = services
    s = await chat.start_session(workspace_id="w1", user_id="v1")
    with pytest.raises(ValidationError):
        await chat.send_message(workspace_id="w1", session_id=s.id, content="   ")
