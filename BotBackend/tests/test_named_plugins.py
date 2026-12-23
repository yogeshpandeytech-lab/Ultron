"""A plugin the owner names is found, only when it is connected and the word plugin/MCP is there."""
from app.services import mcp_manager as mm


class _FakeManager:
    def list_statuses(self):
        return {"fetch": {"error": None}, "notion-mcp": {"error": "HTTPStatusError"}, "time": {"error": None}}

    def list_tools(self, enabled_only=False):
        return [
            {"server_id": "fetch", "wire_name": "mcp__fetch__fetch"},
            {"server_id": "notion-mcp", "wire_name": "mcp__notion-mcp__search"},
            {"server_id": "time", "wire_name": "mcp__time__get_current_time"},
        ]


def test_named_plugin_is_found(monkeypatch):
    monkeypatch.setattr(mm, "get_mcp_manager", lambda: _FakeManager())
    assert mm.named_plugins("fetch plugin se https://example.com padho") == {"fetch": ["mcp__fetch__fetch"]}
    assert mm.named_plugins("time MCP se abhi ka time batao") == {"time": ["mcp__time__get_current_time"]}


def test_ordinary_words_and_down_plugins_do_not_count(monkeypatch):
    monkeypatch.setattr(mm, "get_mcp_manager", lambda: _FakeManager())
    assert mm.named_plugins("abhi kitna time hua hai") == {}
    assert mm.named_plugins("notion plugin mein note banao") == {}


class _GithubManager(_FakeManager):
    def list_statuses(self):
        return {"github-remote": {"error": None}, "time": {"error": None}}

    def list_tools(self, enabled_only=False):
        return [
            {"server_id": "github-remote", "wire_name": "mcp__github-remote__list_repos"},
            {"server_id": "time", "wire_name": "mcp__time__get_current_time"},
        ]


def test_a_distinctive_plugin_name_is_enough(monkeypatch):
    monkeypatch.setattr(mm, "get_mcp_manager", lambda: _GithubManager())
    assert mm.named_plugins("github pe mere repos dikhao") == {"github-remote": ["mcp__github-remote__list_repos"]}
    assert mm.named_plugins("abhi time kya hua") == {}


def test_a_web_address_in_chat_is_a_tool_job():
    from app.services.routes.chat_service import _mentions_web_address

    assert _mentions_web_address("https://example.com ki pehli line batao")
    assert _mentions_web_address("www.python.org pe latest version kya hai")
    assert not _mentions_web_address("mere documents mein leave policy kya hai")
