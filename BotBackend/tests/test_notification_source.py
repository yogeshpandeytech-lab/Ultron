"""A notification remembers where it came from, and a reply goes back there first, then the app, then the web."""

from app.services.notification_source import parse_source, reply_task, service_for

CHROME_TOAST = (
    '<toast launch="0|1|Default|Chrome|0|https://web.whatsapp.com/|n#https://web.whatsapp.com#123@lid">'
    '<visual><binding><text>Neeraj</text><text>hello</text>'
    '<text placement="attribution">web.whatsapp.com</text></binding></visual></toast>'
)


def test_a_website_notification_keeps_browser_profile_and_site():
    source = parse_source("Chrome", CHROME_TOAST)
    assert source["browser"] == "Google Chrome"
    assert source["profile"] == "Default"
    assert source["site"] == "https://web.whatsapp.com/"
    assert source["launch"].startswith("0|1|Default")


def test_the_site_is_read_from_the_attribution_line_when_launch_has_none():
    toast = '<toast><visual><binding><text>A</text><text placement="attribution">app.slack.com</text></binding></visual></toast>'
    assert parse_source("MSEdge", toast)["site"] == "https://app.slack.com/"


def test_only_known_app_links_are_kept():
    assert parse_source("MSTeams_8wekyb3d8bbwe!MSTeams", '<toast launch="msteams:/l/chat/0/0?users=x">')["link"].startswith("msteams:")
    assert parse_source("Bad!App", '<toast launch="file:///C:/evil.exe">')["link"] == ""
    assert parse_source("Bad!App", '<toast launch="cmd /c del">')["link"] == ""


def test_site_and_app_belong_to_the_same_service():
    assert service_for("Google Chrome", "https://web.whatsapp.com/")["app"] == "WhatsApp"
    assert service_for("Microsoft Teams")["site"] == "https://teams.microsoft.com/"
    assert service_for("Some Unknown App") is None


def test_reply_from_a_website_tries_the_same_place_then_the_app():
    draft = {"app": "Google Chrome", "sender": "Neeraj", "draft_reply": "Haan, aata hoon",
             "source": parse_source("Chrome", CHROME_TOAST)}
    task = reply_task(draft, "clicked the notification again in Google Chrome")
    assert task.index("1. ULTRON already clicked") < task.index("Stay in the browser profile") < task.index(
        "If that chat is not there, open the WhatsApp desktop app")
    assert "Haan, aata hoon" in task and "web.whatsapp.com" in task


def test_reply_from_a_desktop_app_falls_back_to_its_website():
    draft = {"app": "WhatsApp", "sender": "Ravi", "draft_reply": "ok",
             "source": parse_source("5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App", "<toast>")}
    task = reply_task(draft, "opened the app that sent the notification")
    assert "desktop app" not in task  # it already came from the app
    assert "open https://web.whatsapp.com/ in the browser" in task


def test_an_unknown_app_asks_ultron_to_work_out_the_app_or_site():
    task = reply_task({"app": "Zoho Cliq", "sender": "Asha", "draft_reply": "ok", "source": {}}, "")
    assert "Open Zoho Cliq" in task and "search the web" in task


def test_a_whatsapp_web_notification_is_named_whatsapp_and_gets_a_draft(monkeypatch, tmp_path):
    import shutil
    import sqlite3

    from app.services import notification_drafts, system_notification_watcher as watcher

    db = tmp_path / "wpn.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE Notification (Id INTEGER, HandlerId INTEGER, Payload BLOB)")
    conn.execute("CREATE TABLE NotificationHandler (RecordId INTEGER, PrimaryId TEXT)")
    conn.execute("INSERT INTO NotificationHandler VALUES (1, 'Chrome')")
    conn.execute("INSERT INTO Notification VALUES (5, 1, ?)", (CHROME_TOAST.encode(),))
    conn.commit()
    conn.close()
    monkeypatch.setattr(watcher.os.path, "expandvars", lambda _p: str(db))
    monkeypatch.setattr(watcher.shutil, "copy2", lambda src, dst: shutil.copyfile(src, dst) if src == str(db) else None)

    _, items = watcher._read_new_notifications(1)
    assert items[0]["app"] == "WhatsApp"
    assert items[0]["source"]["browser"] == "Google Chrome"
    assert notification_drafts.is_important_notification(items[0]["app"], items[0]["title"], items[0]["body"])


def test_a_spoken_reply_order_finds_the_persons_notification():
    from app.services.notification_source import find_notification_for_request

    notes = [{"title": "Claude", "app": "Claude"}, {"title": "Vishal Tara", "app": "WhatsApp"}]
    assert find_notification_for_request("Vishal ko reply karo ki main aa raha hoon", notes)["app"] == "WhatsApp"
    assert find_notification_for_request("Vishal ke baare mein batao", notes) is None  # not a reply order
    assert find_notification_for_request("Ravi ko message bhejo", notes) is None


def test_a_plugin_tool_for_something_else_does_not_fit_the_goal(monkeypatch):
    from app.nexus.application.registry import build_default_registry
    import app.services.mcp_manager as mm

    registry = build_default_registry()
    registry._commands["mcp__ads__gaql_search"] = {
        "name": "mcp__ads__gaql_search", "source": "mcp",
        "description": "[MCP:ads] Run a GAQL query against a Google Ads customer account",
    }
    monkeypatch.setattr(mm, "named_plugins", lambda text: {})
    assert not registry.plugin_fits_goal("mcp__ads__gaql_search", "Vishal ko WhatsApp par reply karo")
    assert registry.plugin_fits_goal("mcp__ads__gaql_search", "Google Ads account ki GAQL query chalao")


def test_the_profile_name_comes_from_the_browsers_profile_list(monkeypatch, tmp_path):
    import json

    from app.services import notification_source as ns

    (tmp_path / "Local State").write_text(json.dumps(
        {"profile": {"info_cache": {"Profile 2": {"name": "Tech", "user_name": "tech@example.com"}}}}))
    monkeypatch.setitem(ns._USER_DATA, "Google Chrome", str(tmp_path))
    toast = CHROME_TOAST.replace("|Default|", "|Profile 2|")
    source = parse_source("Chrome", toast)
    assert (source["profile"], source["profile_name"], source["profile_email"]) == ("Profile 2", "Tech", "tech@example.com")

    task = reply_task({"app": "WhatsApp", "sender": "Vishal", "draft_reply": "ok", "source": source}, "")
    assert 'profile named "Tech"' in task and "never another profile" in task
    assert "tech@example.com" not in task  # the email is not sent to the model


def test_log_lines_never_keep_api_keys():
    from app.core.logging_config import _redact_line

    line = _redact_line("GET https://generativelanguage.googleapis.com/v1beta/models?key=AQ.Ab8RNabcdefghijklmnopqrstuvwxyz0123 401")
    assert "AQ.Ab8" not in line and "key=[REDACTED]" in line
    assert _redact_line("plain words stay") == "plain words stay"
