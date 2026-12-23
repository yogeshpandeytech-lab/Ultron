"""Events of a desktop task started from chat must also reach the app (approval box, task bar)."""
import asyncio

from app.communication import websocket_manager as wm
from app.services.routes.chat_service import ChatService


def _sent(monkeypatch):
    sent = []

    async def fake_send(user_id, message, *, channel="nexus"):
        sent.append((user_id, message["type"], channel))

    monkeypatch.setattr(wm.websocket_manager, "send_to_user", fake_send)
    return sent


def test_waiting_for_approval_is_sent_to_the_app(monkeypatch):
    sent = _sent(monkeypatch)
    res = {"type": "nexus.task.waiting_confirmation", "plan_id": "p1", "action": "app.close"}
    asyncio.run(ChatService._send_task_event_to_app("2", res))
    assert sent == [("2", "nexus.task.waiting_confirmation", "nexus")]


def test_question_is_sent_to_the_app(monkeypatch):
    sent = _sent(monkeypatch)
    asyncio.run(ChatService._send_task_event_to_app("2", {"type": "nexus.task.clarification", "plan_id": "p2"}))
    assert sent == [("2", "nexus.task.clarification", "nexus")]


def test_finished_task_reaches_the_app_so_its_task_bar_clears(monkeypatch):
    sent = _sent(monkeypatch)
    asyncio.run(ChatService._send_task_event_to_app("2", {"type": "nexus.task.completed"}))
    assert sent == [("2", "nexus.task.completed", "nexus")]


def test_non_task_replies_are_not_sent_to_the_app(monkeypatch):
    sent = _sent(monkeypatch)
    asyncio.run(ChatService._send_task_event_to_app("2", {"type": "nexus.error"}))
    assert sent == []


def test_outcome_after_approval_goes_back_to_the_chat(monkeypatch):
    from app.services.routes import chat_service as cs

    sent = []

    async def fake_send(user_id, message, *, channel="nexus"):
        sent.append((user_id, message, channel))

    monkeypatch.setattr(wm.websocket_manager, "send_to_user", fake_send)
    asyncio.run(ChatService._send_task_event_to_app("2", {"type": "nexus.task.waiting_confirmation", "plan_id": "p9"}))
    sent.clear()
    asyncio.run(cs.post_outcome_to_chat("p9", {"type": "nexus.task.completed", "message": "Closed CalculatorApp"}))
    assert sent == [("2", {"type": "result", "data": {"answer": "Closed CalculatorApp"}}, "chat")]
    # only once, and never for a task that did not start in chat
    asyncio.run(cs.post_outcome_to_chat("p9", {"message": "again"}))
    asyncio.run(cs.post_outcome_to_chat("other", {"message": "x"}))
    assert len(sent) == 1
