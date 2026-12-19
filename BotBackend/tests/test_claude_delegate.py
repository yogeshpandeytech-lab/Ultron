"""claude.delegate: hands work to Claude Code only when allowed, and reports the real outcome."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from app.nexus.application.claude_runner import ClaudeRunner
from app.nexus.application.orchestrator import _loop_guard_reason

_FAKE_CLI = r'''
import json, sys
task = sys.stdin.read()
mode = "{mode}"
def out(o): print(json.dumps(o), flush=True)
out({{"type": "system", "subtype": "init"}})
out({{"type": "assistant", "message": {{"content": [
    {{"type": "text", "text": "Looking at the bug"}},
    {{"type": "tool_use", "name": "Edit", "input": {{"file_path": "app.py"}}}}]}}}})
if mode == "success":
    out({{"type": "result", "subtype": "success", "is_error": False, "result": "Fixed: " + task,
         "total_cost_usd": 0.12, "num_turns": 3}})
elif mode == "max_turns":
    out({{"type": "result", "subtype": "error_max_turns", "is_error": True, "num_turns": 15}})
else:
    sys.stderr.write("auth failed\n"); sys.exit(1)
'''


def _runner(tmp_path: Path, mode: str) -> ClaudeRunner:
    script = tmp_path / f"fake_claude_{mode}.py"
    script.write_text(_FAKE_CLI.format(mode=mode), encoding="utf-8")
    runner = ClaudeRunner(cli_path=str(script), allowed_dirs=[str(tmp_path)], timeout_seconds=60)
    runner.build_command = lambda cli: [sys.executable, cli]  # type: ignore[method-assign]
    return runner


@pytest.mark.asyncio
async def test_nothing_runs_without_the_users_yes(tmp_path: Path) -> None:
    res = await _runner(tmp_path, "success").run("fix the bug", str(tmp_path), confirmed=False)
    assert res["ok"] is False and "confirmation" in res["error"]


@pytest.mark.asyncio
async def test_missing_cli_is_reported_not_faked(tmp_path: Path) -> None:
    runner = ClaudeRunner(cli_path=str(tmp_path / "no_such_claude.exe"), allowed_dirs=[str(tmp_path)])
    res = await runner.run("fix the bug", str(tmp_path), confirmed=True)
    assert res["ok"] is False and "not installed" in res["error"]


@pytest.mark.asyncio
async def test_folder_outside_the_allowed_list_is_refused(tmp_path: Path) -> None:
    res = await _runner(tmp_path, "success").run("fix", "C:/Windows", confirmed=True)
    assert res["ok"] is False and "only work inside" in res["error"]


@pytest.mark.asyncio
async def test_success_reports_changed_files_and_cost(tmp_path: Path) -> None:
    progress: list[str] = []

    async def on_progress(line: str) -> None:
        progress.append(line)

    res = await _runner(tmp_path, "success").run(
        "fix the login bug", str(tmp_path), confirmed=True, on_progress=on_progress
    )
    assert res["ok"] is True and res["status"] == "completed"
    assert res["files_changed"] == ["app.py"]
    assert res["cost_usd"] == 0.12 and res["turns"] == 3
    assert "Edit app.py" in progress


@pytest.mark.asyncio
async def test_step_limit_is_a_failure_not_a_success(tmp_path: Path) -> None:
    res = await _runner(tmp_path, "max_turns").run("fix", str(tmp_path), confirmed=True)
    assert res["ok"] is False and "step limit" in res["error"]


@pytest.mark.asyncio
async def test_cli_crash_is_a_failure(tmp_path: Path) -> None:
    res = await _runner(tmp_path, "crash").run("fix", str(tmp_path), confirmed=True)
    assert res["ok"] is False and "without a result" in res["error"]


@pytest.mark.asyncio
async def test_secrets_are_masked_before_sending(tmp_path: Path) -> None:
    res = await _runner(tmp_path, "success").run(
        "use key sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789 to fix", str(tmp_path), confirmed=True
    )
    assert "abcdefghijklmnopqrstuvwxyz0123456789" not in json.dumps(res)


def test_cli_does_not_get_ultrons_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "gsk_x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-x")
    env = ClaudeRunner.child_env()
    assert "GROQ_API_KEY" not in env and env["ANTHROPIC_API_KEY"] == "sk-ant-x"


def test_claude_delegate_always_needs_confirmation() -> None:
    from app.nexus.application.policy import get_action_policy

    _, needs_confirmation, _ = get_action_policy("claude.delegate")
    assert needs_confirmation is True


def test_loop_guard_spots_repeats_and_back_and_forth() -> None:
    a, b = ("app.open", '{"app": "x"}'), ("browser.open_url", '{"url": "y"}')
    assert _loop_guard_reason([a], a) is None
    assert "repeating" in (_loop_guard_reason([a, a], a) or "")
    assert "back and forth" in (_loop_guard_reason([a, b, a], b) or "")
    scroll = ("input.scroll", '{"amount": -3}')
    assert _loop_guard_reason([scroll, scroll, scroll], scroll) is None


def test_quota_used_up_model_is_skipped_for_a_while() -> None:
    from app.core.exceptions import ProviderError
    from app.providers.llm import orchestrator as o

    o._QUOTA_COOLDOWN.clear()
    o._note_quota_error("groq/x", ProviderError("Groq 429: Rate limit reached ... requests per day (RPD): Limit 100"))
    assert o._cooling_down("groq/x") is True
    o._note_quota_error("groq/y", ProviderError("model not found"))
    assert o._cooling_down("groq/y") is False
    o._QUOTA_COOLDOWN.clear()


@pytest.mark.asyncio
async def test_second_answer_for_an_answered_step_does_not_fail_the_task() -> None:
    import time
    from types import SimpleNamespace

    from app.nexus.application.orchestrator import NexusOrchestrator
    from app.nexus.domain.actions import NexusAction
    from app.nexus.domain.segmented_plan import SegmentedTaskPlan, TaskSegment

    seg = TaskSegment(segment_index=1, title="Step 1", description="", action=NexusAction(action="file.create", parameters={"path": "a.txt"}))
    seg.status = "running"
    plan = SegmentedTaskPlan(plan_id="p1", user_id="u1", goal="g", summary="s", segments=[seg], created_at=time.time())
    fake_self = SimpleNamespace(_active_plans={"p1": plan}, repository=None, _react_pauses={})
    res = await NexusOrchestrator.confirm_task_segment(fake_self, user_id="u1", plan_id="p1", segment_id=seg.id, approved=True)
    assert res["type"] == "nexus.task.confirmation_ignored"
