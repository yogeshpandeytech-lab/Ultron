"""Google connector: sign-in address, tokens kept and renewed, tools, Gmail watcher."""

import asyncio
import json
import time
from urllib.parse import parse_qs, urlparse

import pytest

from app.services import gmail_watcher, google_account, google_tools, notification_source


@pytest.fixture
def store(monkeypatch):
    saved: dict[str, str] = {}

    def fake_store(values, remove=None):
        saved.update(values)
        for name in remove or []:
            saved.pop(name, None)
        for k, v in values.items():
            monkeypatch.setenv(k, v)
        for name in remove or []:
            monkeypatch.delenv(name, raising=False)

    monkeypatch.setattr(google_account, "_store", fake_store)
    for name in (google_account.CLIENT_ID_NAME, google_account.CLIENT_SECRET_NAME, google_account.ACCOUNT_NAME):
        monkeypatch.delenv(name, raising=False)
    return saved


def test_client_from_downloaded_json_and_sign_in_address(store):
    google_account.save_client(client_json=json.dumps({"installed": {
        "client_id": "123-abc.apps.googleusercontent.com", "client_secret": "s3cret"}}))
    st = google_account.status()
    assert st["client_saved"] and not st["connected"] and st["missing_scopes"] == []
    url = google_account.start_sign_in("http://127.0.0.1:8000/api/v1/google/callback")
    q = parse_qs(urlparse(url).query)
    assert q["access_type"] == ["offline"] and q["code_challenge_method"] == ["S256"]
    assert "https://www.googleapis.com/auth/gmail.readonly" in q["scope"][0].split()


def test_wrong_client_id_is_refused(store):
    with pytest.raises(ValueError):
        google_account.save_client("not-a-google-id", "x")


def test_token_is_renewed_when_old(store, monkeypatch):
    store_account = {"access_token": "old", "refresh_token": "r", "expires_at": time.time() + 10, "email": "a@b.c"}
    monkeypatch.setenv(google_account.ACCOUNT_NAME, json.dumps(store_account))

    class Resp:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"access_token": "fresh", "expires_in": 3600}

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        async def post(self, url, data):
            assert data["grant_type"] == "refresh_token"
            return Resp()

    monkeypatch.setattr(google_account.httpx, "AsyncClient", Client)
    assert asyncio.run(google_account.access_token()) == "fresh"
    assert json.loads(store[google_account.ACCOUNT_NAME])["access_token"] == "fresh"


def test_tools_say_connect_google_when_not_signed_in(store):
    result = asyncio.run(google_tools.exec_gmail_search(query="is:unread"))
    assert result["ok"] is False and result["auth_required"] is True


def test_reply_to_a_gmail_item_goes_through_gmail():
    item = gmail_watcher.to_inbox_item({"id": "m1", "thread_id": "t1", "from": "Neeraj Kumar <n@x.com>",
                                        "subject": "Invoice", "snippet": "Please check"})
    assert item["title"] == "Neeraj Kumar" and item["app"] == "Gmail"
    steps = notification_source.route_steps("Gmail", item["title"], item["source"], "")
    assert 'reply_to_id="m1"' in steps[0]


def test_watcher_first_check_announces_nothing_then_new_mail_goes_to_inbox(store, monkeypatch, tmp_path):
    monkeypatch.setenv(google_account.ACCOUNT_NAME, json.dumps({"refresh_token": "r"}))
    monkeypatch.setattr(gmail_watcher, "_SEEN_PATH", tmp_path / "seen.json")
    mails = [{"id": "a", "thread_id": "ta", "from": "X <x@y.z>", "subject": "old", "snippet": ""}]

    async def fake_list(query, n):
        return list(mails)

    recorded = []
    monkeypatch.setattr(google_tools, "list_mail", fake_list)
    monkeypatch.setattr("app.services.google_sync_service.GoogleSyncStore.ingest_gmail_messages", lambda self, m: len(m))
    monkeypatch.setattr("app.services.notification_drafts.record_notification", lambda item: recorded.append(item) or item)

    async def no_draft(item):
        return None

    monkeypatch.setattr("app.services.notification_drafts.create_draft_if_important", no_draft)
    monkeypatch.setattr("app.services.laptop_watch.on_notification", lambda item, draft: "")
    assert asyncio.run(gmail_watcher.check_once()) == 0
    mails.insert(0, {"id": "b", "thread_id": "tb", "from": "Neeraj <n@x.com>", "subject": "new", "snippet": "hi"})
    assert asyncio.run(gmail_watcher.check_once()) == 1
    assert recorded[0]["id"] == "gmail-b" and recorded[0]["source"]["gmail_id"] == "b"


def test_chat_sends_google_data_questions_to_the_task_loop():
    from app.services.routes.google_question import asks_about_google_data as _asks_about_google_data

    assert _asks_about_google_data("aaj ki latest email batao")
    assert _asks_about_google_data("kal ki meetings kya hain")
    assert _asks_about_google_data("मेरी आखिरी 3 ईमेल दिखाओ")
    assert not _asks_about_google_data("email kaise likhte hain?")
    assert not _asks_about_google_data("hello kaise ho")


def test_new_permission_is_asked_at_next_sign_in(store, monkeypatch):
    google_account.save_client("1-a.apps.googleusercontent.com", "s")
    monkeypatch.setenv(google_account.ACCOUNT_NAME, json.dumps({"refresh_token": "r", "scopes": google_account.SCOPES}))
    yt = "https://www.googleapis.com/auth/youtube.readonly"
    google_account.ask_for_scopes([yt])
    assert google_account.status()["missing_scopes"] == [yt]
    q = parse_qs(urlparse(google_account.start_sign_in("http://127.0.0.1:8000/api/v1/google/callback")).query)
    assert yt in q["scope"][0].split()


def test_any_api_only_calls_google_addresses():
    from app.services import google_any_api

    r = asyncio.run(google_any_api.exec_google_read(url="https://evil.example.com/steal"))
    assert r["ok"] is False and "googleapis.com" in r["error"]
    r = asyncio.run(google_any_api.exec_google_change(url="https://youtube.googleapis.com/youtube/v3/videos", method="GET"))
    assert r["ok"] is False


def test_discovery_methods_have_full_addresses():
    from app.services.google_any_api import _all_methods, _narrowest

    doc = {"rootUrl": "https://youtube.googleapis.com/", "servicePath": "", "resources": {"channels": {"methods": {
        "list": {"id": "youtube.channels.list", "httpMethod": "GET", "path": "youtube/v3/channels",
                 "scopes": ["https://www.googleapis.com/auth/youtube", "https://www.googleapis.com/auth/youtube.readonly"]}}}}}
    m = _all_methods(doc)[0]
    assert m["url"] == "https://youtube.googleapis.com/youtube/v3/channels"
    assert _narrowest(m["scopes"], "GET").endswith("youtube.readonly")
