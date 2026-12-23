"""The bell icon's review list: scheduled runs and pending drafts, gone once seen."""

from datetime import date


def test_runs_and_drafts_show_until_seen(tmp_path, monkeypatch):
    from app.services import notification_drafts, review_items
    from app.services.organizer_service import OrganizerService

    org = OrganizerService(db_path=tmp_path / "org.db")
    task = org.create_task(title="Morning briefing", due_date=date.today().isoformat(), due_time="09:00")
    org.set_auto_run(task["id"], True, user_id="2")
    today = date.today().isoformat()
    org.record_run(task["id"], {"date": today, "status": "failed", "summary": "Planner error"})
    monkeypatch.setattr("app.services.organizer_service.get_organizer_service", lambda: org)
    monkeypatch.setattr(review_items, "_SEEN_FILE", tmp_path / "seen.json")
    monkeypatch.setattr(notification_drafts, "get_inbox_state", lambda: {"drafts": [
        {"id": "d1", "status": "pending", "app": "WhatsApp", "sender": "Neeraj", "created_at": 1},
        {"id": "d2", "status": "sent", "app": "WhatsApp", "sender": "X", "created_at": 1},
    ]})

    items = review_items.pending("2")
    assert [i["kind"] for i in items] == ["run", "draft"]
    assert items[0]["status"] == "failed" and items[0]["link"] == f"/tasks#task-{task['id']}"
    assert "1 kaam fail" in review_items.spoken_summary(items)
    assert review_items.pending("99") == items[1:]  # another user's run is not shown

    assert review_items.mark_seen([i["id"] for i in items]) == 2
    assert review_items.pending("2") == []


def test_spoken_answer_counts_only_right_after_the_reminder(monkeypatch):
    from app.services import review_items

    assert review_items.answer_to_reminder("2", "haan") is None  # nothing was asked
    review_items.mark_asked("2")
    assert review_items.answer_to_reminder("2", "volume badhao") is None  # a new order, not an answer
    assert review_items.answer_to_reminder("2", "Haan, dikhao!") is True
    assert review_items.answer_to_reminder("2", "haan") is None  # answered once
    review_items.mark_asked("2")
    assert review_items.answer_to_reminder("2", "abhi nahi") is False
