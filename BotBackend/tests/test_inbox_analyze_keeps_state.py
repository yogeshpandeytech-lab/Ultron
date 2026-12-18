"""Deep Analyze must not lose notifications that arrive while the models think, nor hide its own draft."""

import asyncio

import pytest

from app.services import notification_drafts as nd


@pytest.mark.asyncio
async def test_new_notifications_survive_and_a_dismissed_draft_comes_back(monkeypatch, tmp_path):
    monkeypatch.setattr(nd, "_STATE_FILE", tmp_path / "inbox.json")

    async def slow_draft(*_):
        nd.record_notification({"id": "n2", "app": "Teams", "title": "Ravi", "body": "arrived meanwhile"})
        return "On it."

    async def no_model(*_, **__):
        raise asyncio.TimeoutError

    monkeypatch.setattr(nd, "_generate_reply_draft", slow_draft)
    monkeypatch.setattr("app.providers.llm.orchestrator.LLMOrchestrator.chat", no_model)
    ask = dict(notification_id="n1", app="Teams", title="Priya", body="Can you confirm?")
    first = (await nd.analyze_notification_deep(**ask))["draft"]
    assert [n["id"] for n in nd.get_inbox_state()["notifications"]] == ["n2"]
    nd.set_draft_status(first["id"], "dismissed")
    again = (await nd.analyze_notification_deep(**ask))["draft"]
    assert again["id"] == first["id"] and again["status"] == "pending"
