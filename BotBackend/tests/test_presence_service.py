"""
Unit & API tests for Opt-In Owner Visual Presence & Source-Named Update Gate.

Strictly hermetic: all state files live under pytest `tmp_path`.
"""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path

import numpy as np
import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image

from app.core.middleware.jwt_handler import get_current_user
from app.main import create_app
from app.services.presence_service import PresenceService, get_presence_service


def _encode_png_b64(arr: np.ndarray, *, data_url: bool = False) -> str:
    img = Image.fromarray(arr.astype(np.uint8), mode="RGB")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}" if data_url else b64


def _make_owner_image(*, noise_seed: int | None = None) -> str:
    """Create a structured synthetic portrait-like 96x96 RGB image."""
    h, w = 96, 96
    yy, xx = np.mgrid[0:h, 0:w]
    arr = np.zeros((h, w, 3), dtype=np.float32)
    # Warm background gradient
    arr[:, :, 0] = 40 + 0.5 * xx
    arr[:, :, 1] = 30 + 0.4 * yy
    arr[:, :, 2] = 60
    # Brighter central oval + asymmetric features
    dist = ((xx - 48) / 22.0) ** 2 + ((yy - 46) / 28.0) ** 2
    mask = dist < 1.0
    arr[mask, 0] = 210
    arr[mask, 1] = 175
    arr[mask, 2] = 145
    # Eyes & mouth markers
    arr[36:42, 36:43] = [30, 30, 40]
    arr[36:42, 53:60] = [30, 30, 40]
    arr[58:62, 40:56] = [140, 60, 60]
    if noise_seed is not None:
        rng = np.random.default_rng(noise_seed)
        arr = np.clip(arr + rng.normal(0, 4.0, size=arr.shape), 0, 255)
    return _encode_png_b64(arr)


def _make_different_image() -> str:
    """Create a completely different blue/cyan checkerboard image."""
    h, w = 96, 96
    yy, xx = np.mgrid[0:h, 0:w]
    checker = ((xx // 12 + yy // 12) % 2).astype(np.float32)
    arr = np.zeros((h, w, 3), dtype=np.float32)
    arr[:, :, 0] = 10 + 25 * checker
    arr[:, :, 1] = 80 + 140 * checker
    arr[:, :, 2] = 180 + 70 * (1.0 - checker)
    return _encode_png_b64(arr)


def test_presence_disabled_by_default(tmp_path: Path):
    profile_path = tmp_path / "owner_face_profile.json"
    svc = PresenceService(
        profile_path=profile_path,
        inbox_loader=lambda: {"notifications": [], "drafts": []},
        email_loader=lambda: [],
    )

    status = svc.get_status()
    assert status["enabled"] is False
    assert status["enrolled"] is False

    owner_img = _make_owner_image()
    svc.enroll(owner_img)

    # Even after enrolling, verify must remain inactive while enabled=False
    res = svc.verify(owner_img)
    assert res["owner_verified"] is False
    assert res["reason"] == "disabled"


def test_presence_enroll_and_verify_match_vs_mismatch(tmp_path: Path):
    profile_path = tmp_path / "owner_face_profile.json"
    svc = PresenceService(
        profile_path=profile_path,
        inbox_loader=lambda: {"notifications": [], "drafts": []},
        email_loader=lambda: [],
    )
    svc.update_config(enabled=True)

    # Before enrollment
    pre = svc.verify(_make_owner_image())
    assert pre["owner_verified"] is False
    assert pre["reason"] == "not_enrolled"

    owner_img = _make_owner_image()
    enrolled_status = svc.enroll(owner_img)
    assert enrolled_status["enrolled"] is True
    assert enrolled_status["descriptor_dim"] > 0

    # Verify raw photo is NOT stored on disk
    persisted = json.loads(profile_path.read_text(encoding="utf-8"))
    assert "image_base64" not in persisted
    assert isinstance(persisted["descriptor"], list)

    # Matching (slightly perturbed) image verifies
    noisy_owner_img = _make_owner_image(noise_seed=42)
    match_res = svc.verify(noisy_owner_img)
    assert match_res["owner_verified"] is True
    assert match_res["similarity"] >= 0.82

    # Completely different image fails verification
    diff_res = svc.verify(_make_different_image())
    assert diff_res["owner_verified"] is False
    assert diff_res["reason"] == "mismatch"
    assert diff_res["similarity"] < 0.82

    # Clearing enrollment removes descriptor
    cleared = svc.clear_enrollment()
    assert cleared["enrolled"] is False
    assert svc.verify(owner_img)["reason"] == "not_enrolled"


def test_presence_pending_sources_and_cooldown(tmp_path: Path):
    now = [1_000_000.0]
    inbox_data = {
        "notifications": [
            {
                "id": "n1",
                "app": "Microsoft Teams",
                "title": "Alice",
                "body": "Can you review the PR?",
                "timestamp": 999990,
            },
            {
                "id": "n2",
                "app": "LinkedIn",
                "title": "Recruiter",
                "body": "New message",
                "timestamp": 999995,
            },
        ],
        "drafts": [],
    }
    emails_data = [
        {"id": "e1", "sender": "boss@example.com", "subject": "Q4 Plan", "date_str": "2026-12-12"}
    ]

    svc = PresenceService(
        profile_path=tmp_path / "owner_face_profile.json",
        inbox_loader=lambda: inbox_data,
        email_loader=lambda: emails_data,
        time_fn=lambda: now[0],
    )
    owner_img = _make_owner_image()
    svc.enroll(owner_img)
    svc.update_config(enabled=True, cooldown_seconds=120)

    # First verified presence surfaces source-named prompt
    first = svc.verify(owner_img)
    assert first["owner_verified"] is True
    assert first["suppressed"] is False
    assert "Microsoft Teams" in first["pending_sources"]
    assert "LinkedIn" in first["pending_sources"]
    assert "Gmail" in first["pending_sources"]
    assert "Microsoft Teams" in first["prompt_message"]
    assert first["prompt_message"].startswith("Welcome back. You have an update from ")
    assert first["prompt_message"].endswith("Would you like me to read it or act on it?")
    assert len(first["items"]) == 3

    # Within cooldown (30s < 120s): repeat prompt is suppressed
    now[0] += 30.0
    second = svc.verify(owner_img)
    assert second["owner_verified"] is True
    assert second["suppressed"] is True
    assert second["reason"] == "cooldown"
    assert second["prompt_message"] is None
    assert second["items"] == []

    # After cooldown expires (130s > 120s): prompt is emitted again
    now[0] += 130.0
    third = svc.verify(owner_img)
    assert third["owner_verified"] is True
    assert third["suppressed"] is False
    assert "Microsoft Teams" in third["prompt_message"]


@pytest.mark.asyncio
async def test_presence_api_endpoints_and_auth(tmp_path: Path):
    app = create_app()

    # Unauthenticated request must return 401
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://127.0.0.1:8000",
    ) as anon_client:
        unauth = await anon_client.get("/api/v1/presence/status")
        assert unauth.status_code == 401

    test_svc = PresenceService(
        profile_path=tmp_path / "owner_face_profile.json",
        inbox_loader=lambda: {
            "notifications": [{"id": "t1", "app": "Microsoft Teams", "title": "Sam"}],
            "drafts": [],
        },
        email_loader=lambda: [],
    )

    app.dependency_overrides[get_current_user] = lambda: {"UserId": "1", "role": "user"}
    app.dependency_overrides[get_presence_service] = lambda: test_svc

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
        ) as client:
            # GET /status
            status_res = await client.get("/api/v1/presence/status")
            assert status_res.status_code == 200
            assert status_res.json()["enabled"] is False
            assert status_res.json()["enrolled"] is False

            # PUT /config
            cfg_res = await client.put(
                "/api/v1/presence/config",
                json={"enabled": True, "cooldown_seconds": 60, "threshold": 0.80},
            )
            assert cfg_res.status_code == 200
            cfg = cfg_res.json()
            assert cfg["enabled"] is True
            assert cfg["cooldown_seconds"] == 60
            assert cfg["threshold"] == pytest.approx(0.80)

            # POST /enroll (with data URL prefix)
            owner_b64 = _encode_png_b64(
                np.asarray(
                    Image.open(io.BytesIO(base64.b64decode(_make_owner_image()))),
                    dtype=np.uint8,
                ),
                data_url=True,
            )
            enroll_res = await client.post(
                "/api/v1/presence/enroll",
                json={"image_base64": owner_b64},
            )
            assert enroll_res.status_code == 200
            assert enroll_res.json()["enrolled"] is True

            # POST /verify (matching)
            verify_res = await client.post(
                "/api/v1/presence/verify",
                json={"image_base64": _make_owner_image(noise_seed=7)},
            )
            assert verify_res.status_code == 200
            vdata = verify_res.json()
            assert vdata["owner_verified"] is True
            assert "Microsoft Teams" in vdata["pending_sources"]
            assert "Microsoft Teams" in vdata["prompt_message"]

            # DELETE /enroll
            del_res = await client.delete("/api/v1/presence/enroll")
            assert del_res.status_code == 200
            assert del_res.json()["enrolled"] is False

            # POST /verify after delete -> not_enrolled
            after_del = await client.post(
                "/api/v1/presence/verify",
                json={"image_base64": _make_owner_image()},
            )
            assert after_del.status_code == 200
            assert after_del.json()["owner_verified"] is False
            assert after_del.json()["reason"] == "not_enrolled"
    finally:
        app.dependency_overrides.clear()
