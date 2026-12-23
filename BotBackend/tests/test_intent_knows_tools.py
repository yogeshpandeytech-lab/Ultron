"""The intent model is told which plugins are connected, so a request one of them can do becomes a task."""
from app.prompts.query_classifer_prompts import PromptFactory
from app.services import mcp_manager


class _Manager:
    def list_statuses(self):
        return {"brave-search": {"error": "no key"}}

    def list_tools(self, enabled_only=False):
        return [
            {"server_id": "github", "wire_name": "mcp__github__list_issues", "name": "list_issues"},
            {"server_id": "brave-search", "wire_name": "mcp__brave-search__search", "name": "search"},
        ]


def test_connected_plugins_reach_the_intent_prompt(monkeypatch):
    monkeypatch.setattr(mcp_manager, "get_mcp_manager", lambda: _Manager())
    summary = mcp_manager.connected_tools_summary()
    assert summary == "- github: list_issues"  # a plugin that is down is left out
    prompt = PromptFactory.get_prompt("intent_detection", tools_summary=summary)
    assert "- github: list_issues" in prompt and "choose Desktop_Task" in prompt


def test_prompt_without_plugins_has_no_empty_tool_section():
    assert "Tools ULTRON can use right now" not in PromptFactory.get_prompt("intent_detection")
