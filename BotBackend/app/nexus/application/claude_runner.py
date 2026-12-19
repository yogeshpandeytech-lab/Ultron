"""Hand a task to Claude Code (the `claude` CLI) and report honestly what it did.

Used by the `claude.delegate` action. Safety rules:
- runs only after the user said yes (the action always needs confirmation);
- Claude may only work inside the allowed folders, and may read/edit files there but
  not run shell commands or fetch web pages;
- secrets are masked out of the task text, and the CLI does not get ULTRON's keys;
- "done" is reported only when Claude's own result says success.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from app.config import settings
from app.core.sanitizer import mask_secrets

logger = logging.getLogger(__name__)

_ALLOWED_TOOLS = "Read,Edit,Write,Glob,Grep,TodoWrite"
_BLOCKED_TOOLS = "Bash,WebFetch,WebSearch,Read(**/.env),Read(**/*.pem),Read(**/*.key)"
# Environment variables that look like credentials are not passed on to the CLI.
_SECRET_ENV = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|CONNECTION_STRING|DSN", re.IGNORECASE)
_KEEP_ENV = {"ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"}
_MAX_EVENTS = 200

ProgressCallback = Callable[[str], Awaitable[None]]


@dataclass
class ClaudeRun:
    id: str
    task: str
    folder: str
    status: str = "running"  # running | completed | failed | cancelled
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    events: list[str] = field(default_factory=list)
    files_changed: list[str] = field(default_factory=list)
    cost_usd: float | None = None
    turns: int | None = None
    result_text: str = ""
    error: str = ""
    _proc: asyncio.subprocess.Process | None = field(default=None, repr=False)

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "task": self.task,
            "folder": self.folder,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "events": self.events[-50:],
            "files_changed": self.files_changed,
            "cost_usd": self.cost_usd,
            "turns": self.turns,
            "result_text": self.result_text,
            "error": self.error,
        }


class ClaudeRunner:
    def __init__(
        self,
        *,
        cli_path: str | None = None,
        allowed_dirs: list[str] | None = None,
        max_turns: int | None = None,
        timeout_seconds: float | None = None,
        model: str | None = None,
    ) -> None:
        self._cli_path = cli_path if cli_path is not None else settings.CLAUDE_CLI_PATH
        raw_dirs = allowed_dirs if allowed_dirs is not None else [
            d for d in (settings.CLAUDE_ALLOWED_DIRS or "").split(";") if d.strip()
        ]
        self._allowed = [Path(os.path.expanduser(d.strip())).resolve() for d in raw_dirs] or [
            (Path.home() / "Desktop").resolve()
        ]
        self._max_turns = max(1, int(max_turns or settings.CLAUDE_MAX_TURNS or 15))
        self._timeout = float(timeout_seconds or settings.CLAUDE_TIMEOUT_SECONDS or 900)
        self._model = model if model is not None else settings.CLAUDE_MODEL
        self.runs: dict[str, ClaudeRun] = {}

    # ---------------------------------------------------------------- setup
    def find_cli(self) -> str | None:
        if self._cli_path:
            return self._cli_path if Path(self._cli_path).exists() else None
        return shutil.which("claude") or shutil.which("claude.cmd")

    def resolve_folder(self, folder: str | None) -> Path:
        """The folder Claude works in; it must sit inside one of the allowed folders."""
        if not folder or not str(folder).strip():
            return self._allowed[0]
        path = Path(os.path.expanduser(str(folder).strip()))
        if not path.is_absolute():
            path = Path.home() / path
        path = path.resolve()
        for root in self._allowed:
            if path == root or root in path.parents:
                if not path.is_dir():
                    raise ValueError(f"Folder does not exist: {path}")
                return path
        allowed = ", ".join(str(p) for p in self._allowed)
        raise ValueError(f"Claude may only work inside: {allowed}. '{path}' is outside these folders.")

    def build_command(self, cli: str) -> list[str]:
        cmd = [
            cli, "-p",
            "--output-format", "stream-json", "--verbose",
            # Edits inside the folder are allowed; anything else Claude Code would ask about is refused.
            "--permission-mode", "acceptEdits",
            "--allowedTools", _ALLOWED_TOOLS,
            "--disallowedTools", _BLOCKED_TOOLS,
            "--max-turns", str(self._max_turns),
        ]
        if self._model:
            cmd += ["--model", self._model]
        return cmd

    @staticmethod
    def child_env() -> dict[str, str]:
        return {k: v for k, v in os.environ.items() if k in _KEEP_ENV or not _SECRET_ENV.search(k)}

    # ---------------------------------------------------------------- run
    async def run(
        self,
        task: str,
        folder: str | None = None,
        *,
        confirmed: bool = False,
        on_progress: ProgressCallback | None = None,
    ) -> dict[str, Any]:
        if not confirmed:
            return {"ok": False, "error": "Handing work to Claude needs your confirmation first. Nothing was run."}
        task = (task or "").strip()
        if not task:
            return {"ok": False, "error": "No task was given for Claude."}
        cli = self.find_cli()
        if not cli:
            return {
                "ok": False,
                "error": (
                    "Claude Code CLI is not installed on this PC, so nothing was handed to Claude. "
                    "Install it (npm install -g @anthropic-ai/claude-code), sign in once with `claude`, "
                    "or set CLAUDE_CLI_PATH."
                ),
            }
        try:
            workdir = self.resolve_folder(folder)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        masked_task, findings = mask_secrets(task)
        run = ClaudeRun(id=uuid.uuid4().hex[:12], task=masked_task, folder=str(workdir))
        self.runs[run.id] = run
        if findings:
            run.events.append(f"Removed {len(findings)} secret-looking value(s) from the task before sending it.")

        async def note(line: str) -> None:
            line = line.strip()
            if not line:
                return
            run.events.append(line[:300])
            del run.events[:-_MAX_EVENTS]
            if on_progress is not None:
                try:
                    await on_progress(line[:300])
                except Exception:  # progress display must never stop the run
                    pass

        logger.info("Claude run %s starting in %s", run.id, workdir)
        try:
            proc = await asyncio.create_subprocess_exec(
                *self.build_command(cli),
                cwd=str(workdir),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self.child_env(),
            )
        except OSError as exc:
            run.status, run.error, run.finished_at = "failed", f"Could not start Claude Code: {exc}", time.time()
            return self._report(run)
        run._proc = proc
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(masked_task.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

        result_event: dict[str, Any] | None = None

        async def read_stream() -> None:
            nonlocal result_event
            assert proc.stdout is not None
            async for raw in proc.stdout:
                try:
                    event = json.loads(raw.decode("utf-8", errors="replace"))
                except json.JSONDecodeError:
                    continue
                if event.get("type") == "result":
                    result_event = event
                    continue
                for line in self._describe(event, run):
                    await note(line)

        try:
            await asyncio.wait_for(read_stream(), timeout=self._timeout)
            await asyncio.wait_for(proc.wait(), timeout=30)
        except asyncio.TimeoutError:
            self._kill(proc)
            run.status = "failed"
            run.error = f"Stopped: Claude did not finish within {int(self._timeout)} seconds."
        stderr = b""
        if proc.stderr is not None:
            try:
                stderr = await asyncio.wait_for(proc.stderr.read(), timeout=5)
            except asyncio.TimeoutError:
                pass

        run._proc = None
        run.finished_at = time.time()
        if run.status == "cancelled":
            run.error = run.error or "Cancelled by the user."
        elif run.status == "running":
            self._apply_result(run, result_event, proc.returncode, stderr.decode("utf-8", errors="replace"))
        logger.info("Claude run %s finished: %s", run.id, run.status)
        return self._report(run)

    def cancel(self, run_id: str) -> bool:
        run = self.runs.get(run_id)
        if run is None or run.status != "running" or run._proc is None:
            return False
        run.status = "cancelled"
        self._kill(run._proc)
        return True

    def list_runs(self) -> list[dict[str, Any]]:
        return [r.public() for r in sorted(self.runs.values(), key=lambda r: r.started_at, reverse=True)]

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _kill(proc: asyncio.subprocess.Process) -> None:
        if proc.returncode is not None:
            return
        if os.name == "nt":
            # The CLI is a .cmd shim: stop the whole process tree, not just the shell.
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, check=False)
        else:
            proc.kill()

    @staticmethod
    def _describe(event: dict[str, Any], run: ClaudeRun) -> list[str]:
        if event.get("type") != "assistant":
            return []
        lines: list[str] = []
        for item in (event.get("message") or {}).get("content") or []:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text" and str(item.get("text") or "").strip():
                lines.append(str(item["text"]).strip().splitlines()[0])
            elif item.get("type") == "tool_use":
                name = str(item.get("name") or "tool")
                args = item.get("input") or {}
                target = str(args.get("file_path") or args.get("path") or args.get("pattern") or "")
                if name in {"Edit", "Write", "MultiEdit", "NotebookEdit"} and target and target not in run.files_changed:
                    run.files_changed.append(target)
                lines.append(f"{name} {target}".strip())
        return lines

    @staticmethod
    def _apply_result(run: ClaudeRun, result: dict[str, Any] | None, returncode: int | None, stderr: str) -> None:
        if result is None:
            run.status = "failed"
            detail = stderr.strip().splitlines()[-1] if stderr.strip() else f"exit code {returncode}"
            run.error = f"Claude Code stopped without a result ({detail[:300]})."
            return
        run.cost_usd = result.get("total_cost_usd")
        run.turns = result.get("num_turns")
        run.result_text = str(result.get("result") or "")[:4000]
        subtype = str(result.get("subtype") or "")
        if subtype == "success" and not result.get("is_error") and returncode == 0:
            run.status = "completed"
            return
        run.status = "failed"
        if subtype == "error_max_turns":
            run.error = "Stopped: Claude reached the step limit before finishing."
        else:
            run.error = run.result_text[:300] or f"Claude Code reported an error ({subtype or returncode})."

    @staticmethod
    def _report(run: ClaudeRun) -> dict[str, Any]:
        data = run.public()
        if run.status == "completed":
            changed = ", ".join(run.files_changed) if run.files_changed else "no files"
            data["summary"] = f"Claude finished. Changed: {changed}. {run.result_text[:600]}".strip()
            return {"ok": True, **data}
        data["summary"] = f"Claude did not finish the task: {run.error}"
        return {"ok": False, **data}


_runner: ClaudeRunner | None = None


def get_claude_runner() -> ClaudeRunner:
    global _runner
    if _runner is None:
        _runner = ClaudeRunner()
    return _runner
