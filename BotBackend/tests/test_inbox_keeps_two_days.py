"""Inbox notifications and reply drafts older than 2 days are removed by themselves, seen or not."""

from app.services import notification_drafts as nd

NOW = 1_800_000_000


def test_old_notifications_and_drafts_are_dropped():
    state = {
        "notifications": [
            {"id": 1, "timestamp": NOW - 3600},
            {"id": 2, "timestamp": NOW - 3 * 24 * 3600},
            {"id": 3},  # no time: kept
        ],
        "drafts": [
            {"id": "a", "created_at": NOW - 47 * 3600, "status": "pending"},
            {"id": "b", "created_at": NOW - 49 * 3600, "status": "pending"},
        ],
    }
    kept, removed = nd._drop_old(state, now=NOW)
    assert removed
    assert [n["id"] for n in kept["notifications"]] == [1, 3]
    assert [d["id"] for d in kept["drafts"]] == ["a"]


def test_nothing_old_means_nothing_saved():
    state = {"notifications": [{"id": 1, "timestamp": NOW}], "drafts": []}
    assert nd._drop_old(state, now=NOW)[1] is False


def test_get_inbox_state_saves_the_cleaned_inbox(tmp_path, monkeypatch):
    import json
    import time

    file = tmp_path / "inbox_state.json"
    file.write_text(json.dumps({"notifications": [{"id": 1, "timestamp": time.time() - 5 * 24 * 3600}], "drafts": []}))
    monkeypatch.setattr(nd, "_STATE_FILE", file)
    assert nd.get_inbox_state()["notifications"] == []
    assert json.loads(file.read_text())["notifications"] == []
