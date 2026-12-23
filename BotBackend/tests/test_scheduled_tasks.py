"""Tasks ULTRON does by itself at their time: "5 minute baad ..." orders, auto-run tasks, run results, reports."""

from __future__ import annotations

import asyncio
from datetime import datetime

import pytest

from app.services import organizer_service, scheduled_task_runner as runner
from app.services.organizer_service import OrganizerService

NOW = datetime(2026, 12, 22, 17, 0)


@pytest.fixture()
def organizer(tmp_path, monkeypatch):
    service = OrganizerService(tmp_path / "organizer.db")
    monkeypatch.setattr(organizer_service, "get_organizer_service", lambda: service)
    return service


@pytest.mark.parametrize(
    "text, at, order",
    [
        ("5 minute baad Teams mein Neeraj ko hello bhej do", "17:05", "Teams mein Neeraj ko hello bhej do"),
        ("Notepad kholo 10 min baad", "17:10", "Notepad kholo"),
        ("in 2 hours open notepad", "19:00", "open notepad"),
        ("५ मिनट बाद नोटपैड खोलो", "17:05", "नोटपैड खोलो"),
    ],
)
def test_later_orders_are_read(text, at, order):
    when, what = runner.parse_later_order(text, NOW)
    assert when.strftime("%H:%M") == at and what == order


@pytest.mark.parametrize("text", ["notepad kholo", "meeting 5 minute ki thi, notes banao", "2 min baad hi"])
def test_ordinary_sentences_are_not_scheduled(text):
    assert runner.parse_later_order(text, NOW) is None


def test_later_order_becomes_an_auto_run_task(organizer):
    reply = runner.schedule_later_order("2", "5 minute baad Teams mein Neeraj ko hello bhej do", now=NOW)
    assert reply["type"] == "nexus.task.scheduled" and "17:05" in reply["summary"]
    task = organizer.get_task(reply["task_id"])
    assert task["auto_run"] and task["user_id"] == "2" and task["due_time"] == "17:05"
    assert organizer.due_auto_tasks(datetime(2026, 12, 22, 17, 4)) == []
    assert [t["id"] for t in organizer.due_auto_tasks(datetime(2026, 12, 22, 17, 5))] == [task["id"]]


def test_a_due_task_runs_once_and_its_result_is_saved_and_reported(organizer, monkeypatch):
    task = organizer.create_task(title="Notepad kholo", due_date="2026-12-22", due_time="17:00", user_id="2", auto_run=True)
    orders, sent = [], []

    class FakeOrchestrator:
        async def plan_and_execute_task(self, *, user_id, query, **options):
            orders.append((user_id, query, options))
            return {"type": "nexus.task.completed", "summary": "Notepad khul gaya."}

    class FakeSockets:
        async def send_to_user(self, user_id, message, *, channel="nexus"):
            sent.append(message)

        def connected_user_ids(self, *, channel="nexus"):
            return ["2"]

    import app.api.v1.nexus as nexus_api
    import app.communication.websocket_manager as ws

    monkeypatch.setattr(nexus_api, "_orchestrator", FakeOrchestrator())
    monkeypatch.setattr(ws, "websocket_manager", FakeSockets())

    run = asyncio.run(runner.run_task_now(organizer.due_auto_tasks(NOW)[0], NOW))
    assert run["status"] == "done" and orders == [("2", "Notepad kholo", {"scheduled_run": True})]
    saved = organizer.get_task(task["id"])
    assert saved["completed"] and saved["runs"][-1]["summary"] == "Notepad khul gaya."
    assert organizer.due_auto_tasks(NOW) == []  # never twice

    asyncio.run(runner.report_unreported_runs())
    report = [m for m in sent if m.get("type") == "organizer.runs.report"]
    assert report and "Notepad kholo: ho gaya" in report[0]["text"]
    assert organizer.unreported_runs("2") == []


def test_a_task_waiting_for_approval_is_reported_again_later(organizer):
    task = organizer.create_task(title="Hello bhejo", due_date="2026-12-22", user_id="2", auto_run=True)
    organizer.record_run(task["id"], {"date": "2026-12-22", "status": "waiting", "summary": "Approve karo"})
    assert not organizer.get_task(task["id"])["completed"]
    assert len(organizer.unreported_runs("2")) == 1


def test_auto_run_switch_saves_the_owner(organizer):
    task = organizer.create_task(title="Daily report", recurrence="daily")
    updated = organizer.set_auto_run(task["id"], True, user_id="2")
    assert updated["auto_run"] and updated["user_id"] == "2"


def test_a_morning_routine_turned_on_in_the_evening_waits_for_tomorrow(organizer):
    task = organizer.create_task(title="Morning triage", due_time="09:15", recurrence="daily", user_id="2", auto_run=True)
    assert organizer.due_auto_tasks(datetime(2026, 12, 22, 17, 29)) == []
    assert [t["id"] for t in organizer.due_auto_tasks(datetime(2026, 12, 23, 9, 20))] == [task["id"]]


def test_runs_left_unfinished_by_a_restart_are_marked_failed(organizer):
    task = organizer.create_task(title="Hello bhejo", due_date="2026-12-22", user_id="2", auto_run=True)
    organizer.record_run(task["id"], {"date": "2026-12-22", "status": "running", "summary": ""})
    assert organizer.close_unfinished_runs() == 1
    assert organizer.get_task(task["id"])["runs"][-1]["status"] == "failed"


def test_a_routine_that_is_not_a_pc_job_becomes_a_spoken_reminder(organizer, monkeypatch):
    import asyncio

    from app.services import scheduled_task_runner as runner

    class FakeOrchestrator:
        async def plan_and_execute_task(self, **_):
            return {"type": "nexus.task.clarification", "summary": "I could not map 'Evening walk' to a specific action."}

    spoken = []

    async def fake_say(text):
        spoken.append(text)

    class FakeSockets:
        async def send_to_user(self, *a, **k):
            pass

    import app.api.v1.nexus as nexus_api
    import app.communication.websocket_manager as ws

    monkeypatch.setattr(nexus_api, "_orchestrator", FakeOrchestrator())
    monkeypatch.setattr(nexus_api, "say_to_owner", fake_say)
    monkeypatch.setattr(ws, "websocket_manager", FakeSockets())
    task = organizer.create_task(title="Evening walk", due_time="19:00", recurrence="daily", user_id="2", auto_run=True)
    run = asyncio.run(runner.run_task_now(organizer.get_task(task["id"]), datetime(2026, 12, 22, 19, 0)))
    assert run["status"] == "done" and spoken == ["Yaad dila raha hoon: Evening walk."]
