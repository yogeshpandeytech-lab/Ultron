"""Hermetic tests for A2A Specialist Swarm, Cross-AI Verification Mesh, and Zero-Trust AI Governor."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.middleware.jwt_handler import get_current_user
from app.main import create_app
from app.nexus.application.a2a_swarm import (
    A2AAgentCard,
    A2AAgentRegistry,
    SwarmCoordinator,
    get_a2a_registry,
)
from app.nexus.application.registry import build_default_registry
from app.services.ai_governor import AIGovernor, get_ai_governor


@pytest.fixture
def isolated_swarm(tmp_path: Path):
    governor = AIGovernor(storage_path=tmp_path / "ai_governor.json")
    registry = A2AAgentRegistry(storage_path=tmp_path / "a2a_agents.json")
    coordinator = SwarmCoordinator(registry=registry, governor=governor)
    return governor, registry, coordinator


@pytest.mark.asyncio
async def test_goal_decomposition_parallel_execution_and_verifier_mesh(isolated_swarm):
    governor, registry, coordinator = isolated_swarm

    # Default cards seeded on first load
    agent_ids = {a["agent_id"] for a in registry.list_agents()}
    assert {"coder", "researcher", "vision_operator", "verifier"}.issubset(agent_ids)

    goal = "Research best Python async patterns and write Python code to click the browser button"
    sub_tasks = coordinator.decompose_goal(goal)
    sub_agent_ids = {t["agent_id"] for t in sub_tasks}
    assert {"coder", "researcher", "vision_operator"}.issubset(sub_agent_ids)

    active_count = 0
    max_concurrent = 0

    async def fake_runner(agent: A2AAgentCard, sub_goal: str):
        nonlocal active_count, max_concurrent
        if agent.agent_id == "verifier":
            return {
                "confidence": 0.94,
                "notes": ["All specialist outputs are consistent and safe."],
                "cost_usd": 0.0,
            }
        active_count += 1
        max_concurrent = max(max_concurrent, active_count)
        await asyncio.sleep(0.03)
        active_count -= 1
        return {
            "output": f"Result from {agent.agent_id} for: {sub_goal}",
            "cost_usd": 0.02 if agent.is_cloud else 0.0,
        }

    result = await coordinator.execute_swarm(goal, runner_fn=fake_runner)
    assert result["status"] == "completed"
    assert max_concurrent >= 2, "Specialists should execute concurrently via asyncio.gather"
    assert result["verification"]["verified"] is True
    assert result["verification"]["confidence"] == 0.94
    assert "consistent" in result["verification"]["notes"][0].lower()
    assert governor.get_status()["spent_today_usd"] == pytest.approx(0.02, abs=1e-6)


@pytest.mark.asyncio
async def test_local_only_privacy_mode_blocks_cloud_specialists(isolated_swarm):
    governor, _, coordinator = isolated_swarm
    governor.update_policy(privacy_mode="local_only")

    async def fake_runner(agent: A2AAgentCard, sub_goal: str):
        return {"output": f"Executed {agent.agent_id}", "cost_usd": 0.0}

    result = await coordinator.execute_swarm(
        "Research docs online and write Python tests",
        runner_fn=fake_runner,
    )
    by_agent = {r["agent_id"]: r for r in result["results"]}
    assert by_agent["researcher"]["status"] == "blocked"
    assert by_agent["researcher"]["reason"] == "privacy_local_only"
    assert by_agent["coder"]["status"] == "completed"
    assert result["status"] == "partial"


@pytest.mark.asyncio
async def test_budget_cap_and_kill_switch_halt_and_resume(isolated_swarm):
    governor, _, coordinator = isolated_swarm
    governor.update_policy(daily_budget_usd=0.005)

    async def fake_runner(agent: A2AAgentCard, sub_goal: str):
        return {"output": f"ok {agent.agent_id}", "cost_usd": 0.0}

    # Researcher has default estimated_cost_usd=0.01 > 0.005 budget
    budget_res = await coordinator.execute_swarm("Research AI benchmarks", runner_fn=fake_runner)
    assert budget_res["results"][0]["status"] == "blocked"
    assert budget_res["results"][0]["reason"] == "budget_exceeded"

    # Activate Global AI Kill-Switch
    governor.update_policy(daily_budget_usd=5.0)
    governor.halt_all(reason="Emergency stop")
    assert governor.check_allowed("coder", is_cloud=False, estimated_cost_usd=0.0)["reason"] == "halted"

    halted_res = await coordinator.execute_swarm("Write Python script", runner_fn=fake_runner)
    assert halted_res["status"] == "halted"
    assert halted_res["results"][0]["status"] == "halted"
    assert halted_res["verification"]["verified"] is False

    # Resume and verify execution succeeds again
    governor.resume_all()
    resumed_res = await coordinator.execute_swarm("Write Python script", runner_fn=fake_runner)
    assert resumed_res["status"] == "completed"
    assert resumed_res["results"][0]["status"] == "completed"


@pytest.mark.asyncio
async def test_audit_ledger_masks_secrets_caps_entries_and_rolls_over_date(tmp_path: Path):
    gov_path = tmp_path / "ai_governor.json"
    governor = AIGovernor(storage_path=gov_path)

    sk_val = "sk-" + "1234567890abcdef" * 2
    gsk_val = "gsk_" + "abcdef1234567890" * 2 + "abcdef"
    secret_text = f"Leaked key {sk_val} and {gsk_val}"
    entry = governor.record_audit(
        agent_id="coder",
        action="delegate",
        status="completed",
        cost_usd=0.25,
        verified=True,
        summary=secret_text,
    )
    assert "sk-1234567890" not in entry["summary"]
    assert "gsk_abcdef" not in entry["summary"]
    assert "[REDACTED_API_KEY]" in entry["summary"]

    # Cap at 200 entries
    for idx in range(215):
        governor.record_audit(
            agent_id="coder",
            action="delegate",
            status="completed",
            cost_usd=0.0,
            verified=True,
            summary=f"step-{idx}",
        )
    ledger = governor.get_status()["audit_ledger"]
    assert len(ledger) == 200
    assert ledger[-1]["summary"] == "step-214"

    # Simulate calendar date change on disk -> spent_today_usd auto-resets
    raw = json.loads(gov_path.read_text(encoding="utf-8"))
    raw["date"] = "2020-01-01"
    raw["spent_today_usd"] = 4.5
    gov_path.write_text(json.dumps(raw), encoding="utf-8")

    reloaded = AIGovernor(storage_path=gov_path)
    assert reloaded.get_status()["spent_today_usd"] == 0.0


def test_swarm_delegate_registered_in_nexus_registry():
    nexus_registry = build_default_registry()
    assert nexus_registry.exists("swarm.delegate")
    meta = nexus_registry.get("swarm.delegate")
    assert "goal" in meta["parameters_schema"]["properties"]


@pytest.mark.asyncio
async def test_admin_swarm_and_governor_http_endpoints(isolated_swarm):
    governor, registry, _ = isolated_swarm
    app = create_app()
    app.dependency_overrides[get_ai_governor] = lambda: governor
    app.dependency_overrides[get_a2a_registry] = lambda: registry
    app.dependency_overrides[get_current_user] = lambda: {
        "user_id": "1",
        "name": "Admin",
        "role": "admin",
    }

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            # 1. GET agents + governor
            r_get = await client.get("/api/v1/admin/swarm/agents")
            assert r_get.status_code == 200
            body = r_get.json()
            assert len(body["agents"]) >= 4
            assert body["governor"]["privacy_mode"] == "balanced"

            # 2. PUT agents (add custom external A2A agent)
            updated_agents = body["agents"] + [
                {
                    "agent_id": "custom_a2a",
                    "name": "Custom External Agent",
                    "skills": ["sql", "analytics"],
                    "model_pipeline": "external",
                    "is_cloud": True,
                    "enabled": True,
                    "endpoint_url": "https://example.invalid/v1/chat/completions",
                    "estimated_cost_usd": 0.02,
                }
            ]
            r_put = await client.put("/api/v1/admin/swarm/agents", json={"agents": updated_agents})
            assert r_put.status_code == 200
            assert any(a["agent_id"] == "custom_a2a" for a in r_put.json()["agents"])

            # 3. PUT governor policy
            r_pol = await client.put(
                "/api/v1/admin/governor/policy",
                json={"daily_budget_usd": 12.5, "privacy_mode": "local_only"},
            )
            assert r_pol.status_code == 200
            assert r_pol.json()["daily_budget_usd"] == 12.5
            assert r_pol.json()["privacy_mode"] == "local_only"

            # 4. POST halt -> POST swarm/run (halted) -> POST resume -> POST swarm/run (completed)
            r_halt = await client.post("/api/v1/admin/governor/halt", json={"reason": "Audit check"})
            assert r_halt.status_code == 200
            assert r_halt.json()["global_halted"] is True

            r_run_halted = await client.post(
                "/api/v1/admin/swarm/run",
                json={"goal": "Refactor Python module"},
            )
            assert r_run_halted.status_code == 200
            assert r_run_halted.json()["status"] == "halted"

            r_resume = await client.post("/api/v1/admin/governor/resume")
            assert r_resume.status_code == 200
            assert r_resume.json()["global_halted"] is False

            r_run_ok = await client.post(
                "/api/v1/admin/swarm/run",
                json={"goal": "Refactor Python module"},
            )
            assert r_run_ok.status_code == 200
            assert r_run_ok.json()["status"] == "completed"
            assert r_run_ok.json()["verification"]["verified"] is True
    finally:
        app.dependency_overrides.clear()
