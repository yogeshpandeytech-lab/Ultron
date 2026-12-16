"""
Unit & API tests for Sprint 3 Backend Organizer (`ULT-109`):
- SQLite persistence (`OrganizerService`)
- CRUD operations
- Date projection accuracy for `none`, `daily`, `weekdays`, and `weekly`
- Per-date completion toggling for recurring tasks vs overall `completed` for one-off tasks
- FastAPI `/api/v1/organizer/tasks` endpoints & auth enforcement

Strictly hermetic: all SQLite files are written under pytest `tmp_path`.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.middleware.jwt_handler import get_current_user
from app.main import create_app
from app.services.organizer_service import OrganizerService, get_organizer_service


# =============================================================================
# Service-level tests: Persistence, CRUD, Recurrence Projection & Toggling
# =============================================================================


def test_organizer_sqlite_persistence_and_crud(tmp_path: Path):
    db_file = tmp_path / "organizer.db"
    svc = OrganizerService(db_path=db_file)

    created = svc.create_task(
        title="Morning Standup",
        notes="Check blockers",
        category="work",
        due_date="2026-12-14",
        due_time="09:30",
        recurrence="none",
    )
    assert created["id"]
    assert created["title"] == "Morning Standup"
    assert created["notes"] == "Check blockers"
    assert created["category"] == "work"
    assert created["due_date"] == "2026-12-14"
    assert created["due_time"] == "09:30"
    assert created["recurrence"] == "none"
    assert created["completed"] is False
    assert created["completed_dates"] == []
    assert created["completed_for_date"] is False
    assert created["created_at"]
    assert created["updated_at"]

    # Re-instantiate service pointing at same SQLite file to verify persistence
    svc_reloaded = OrganizerService(db_path=db_file)
    all_tasks = svc_reloaded.list_tasks()
    assert len(all_tasks) == 1
    assert all_tasks[0]["id"] == created["id"]

    # Update one-off task metadata + overall completion
    updated = svc_reloaded.update_task(
        created["id"],
        title="Morning Sync",
        completed=True,
    )
    assert updated is not None
    assert updated["title"] == "Morning Sync"
    assert updated["completed"] is True
    assert updated["completed_for_date"] is True

    # Delete
    assert svc_reloaded.delete_task(created["id"]) is True
    assert svc_reloaded.delete_task(created["id"]) is False
    assert svc_reloaded.list_tasks() == []


def test_organizer_recurrence_projections(tmp_path: Path):
    svc = OrganizerService(db_path=tmp_path / "organizer.db")

    # 2026-12-14 is Monday; 2026-12-18 is Friday; 2026-12-19 is Saturday;
    # 2026-12-20 is Sunday; 2026-12-21 is next Monday.
    one_off = svc.create_task(
        title="Dentist",
        due_date="2026-12-15",
        recurrence="none",
    )
    undated = svc.create_task(
        title="Someday backlog",
        recurrence="none",
    )
    daily = svc.create_task(
        title="Hydrate",
        due_date="2026-12-14",
        recurrence="daily",
    )
    weekdays = svc.create_task(
        title="Deep Work",
        due_date="2026-12-14",
        recurrence="weekdays",
    )
    weekly = svc.create_task(
        title="Weekly Review",
        due_date="2026-12-14",  # Monday
        recurrence="weekly",
    )

    # Unfiltered list includes all 5
    assert len(svc.list_tasks()) == 5

    # Before anchor date (2026-12-13 Sunday): none should appear
    assert svc.list_tasks("2026-12-13") == []

    # Monday 2026-12-14: daily, weekdays, weekly
    mon_ids = {t["id"] for t in svc.list_tasks("2026-12-14")}
    assert mon_ids == {daily["id"], weekdays["id"], weekly["id"]}

    # Tuesday 2026-12-15: one_off, daily, weekdays (no weekly, no undated)
    tue_ids = {t["id"] for t in svc.list_tasks("2026-12-15")}
    assert tue_ids == {one_off["id"], daily["id"], weekdays["id"]}
    assert undated["id"] not in tue_ids

    # Saturday 2026-12-19 & Sunday 2026-12-20: daily only
    assert {t["id"] for t in svc.list_tasks("2026-12-19")} == {daily["id"]}
    assert {t["id"] for t in svc.list_tasks("2026-12-20")} == {daily["id"]}

    # Next Monday 2026-12-21: daily, weekdays, weekly
    next_mon_ids = {t["id"] for t in svc.list_tasks("2026-12-21")}
    assert next_mon_ids == {daily["id"], weekdays["id"], weekly["id"]}


def test_organizer_per_date_completion_toggling(tmp_path: Path):
    svc = OrganizerService(db_path=tmp_path / "organizer.db")
    daily = svc.create_task(
        title="Take vitamins",
        due_date="2026-12-14",
        recurrence="daily",
    )

    # Complete for 2026-12-14
    toggled_on = svc.update_task(daily["id"], target_date="2026-12-14")
    assert toggled_on is not None
    assert toggled_on["completed_for_date"] is True
    assert toggled_on["completed_dates"] == ["2026-12-14"]

    # Projection on 2026-12-14 shows completed_for_date=True, on 2026-12-15 shows False
    day1 = svc.list_tasks("2026-12-14")[0]
    day2 = svc.list_tasks("2026-12-15")[0]
    assert day1["completed_for_date"] is True
    assert day2["completed_for_date"] is False

    # Explicit completion for 2026-12-15 and toggle off for 2026-12-14
    svc.update_task(daily["id"], target_date="2026-12-15", completed=True)
    toggled_off = svc.update_task(daily["id"], target_date="2026-12-14")
    assert toggled_off is not None
    assert toggled_off["completed_for_date"] is False
    assert toggled_off["completed_dates"] == ["2026-12-15"]


# =============================================================================
# FastAPI Endpoint Tests: /api/v1/organizer/tasks
# =============================================================================


@pytest.mark.asyncio
async def test_organizer_api_auth_and_crud_flow(tmp_path: Path):
    svc = OrganizerService(db_path=tmp_path / "api_organizer.db")
    app = create_app()
    app.dependency_overrides[get_organizer_service] = lambda: svc

    # 1. Unauthenticated request is rejected (401)
    async with AsyncClient(
        transport=ASGITransport(app=app, client=("127.0.0.1", 50000)),
        base_url="http://127.0.0.1:8000",
    ) as unauth_client:
        resp = await unauth_client.get("/api/v1/organizer/tasks")
        assert resp.status_code == 401

    # 2. Authenticated as standard user
    app.dependency_overrides[get_current_user] = lambda: {
        "user_id": "10",
        "role": "user",
        "name": "OwnerUser",
    }

    async with AsyncClient(
        transport=ASGITransport(app=app, client=("127.0.0.1", 50000)),
        base_url="http://127.0.0.1:8000",
    ) as client:
        # POST create recurring weekday task
        create_resp = await client.post(
            "/api/v1/organizer/tasks",
            json={
                "title": "Read 20 pages",
                "notes": "Evening habit",
                "category": "personal",
                "due_date": "2026-12-14",
                "due_time": "20:00",
                "recurrence": "weekdays",
            },
        )
        assert create_resp.status_code == 201
        task = create_resp.json()["task"]
        task_id = task["id"]
        assert task["title"] == "Read 20 pages"
        assert task["recurrence"] == "weekdays"

        # GET projected on Monday 2026-12-14 (present) vs Saturday 2026-12-19 (absent)
        mon_resp = await client.get("/api/v1/organizer/tasks?date=2026-12-14")
        assert mon_resp.status_code == 200
        assert len(mon_resp.json()["tasks"]) == 1
        assert mon_resp.json()["tasks"][0]["completed_for_date"] is False

        sat_resp = await client.get("/api/v1/organizer/tasks?date=2026-12-19")
        assert sat_resp.status_code == 200
        assert sat_resp.json()["tasks"] == []

        # PATCH toggle completion for 2026-12-14
        patch_resp = await client.patch(
            f"/api/v1/organizer/tasks/{task_id}",
            json={"target_date": "2026-12-14"},
        )
        assert patch_resp.status_code == 200
        patched = patch_resp.json()["task"]
        assert patched["completed_for_date"] is True
        assert patched["completed_dates"] == ["2026-12-14"]

        # Invalid date query returns 422
        bad_date_resp = await client.get("/api/v1/organizer/tasks?date=not-a-date")
        assert bad_date_resp.status_code == 422

        # 3. Authenticated as admin also works
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": "1",
            "role": "admin",
            "name": "AdminOwner",
        }
        del_resp = await client.delete(f"/api/v1/organizer/tasks/{task_id}")
        assert del_resp.status_code == 200
        assert del_resp.json() == {"status": "deleted", "id": task_id}

        # Second delete -> 404
        del_missing = await client.delete(f"/api/v1/organizer/tasks/{task_id}")
        assert del_missing.status_code == 404
