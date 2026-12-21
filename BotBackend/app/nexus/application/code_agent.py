"""Policy-guarded CodeAgent for safe Python/PowerShell automation tasks (ULT-106)."""

from __future__ import annotations

import asyncio
import re
import sys
import time
from typing import Any, Literal

from app.core.sanitizer import mask_secrets

_DESTRUCTIVE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\brm\s+-[a-z]*r[a-z]*f\b", re.IGNORECASE), "Recursive forced file deletion (rm -rf)"),
    (re.compile(r"\bremove-item\b[^\n]*-recurse[^\n]*-force", re.IGNORECASE), "Recursive forced PowerShell Remove-Item"),
    (re.compile(r"\bdel\s+/[sfq]", re.IGNORECASE), "Forced recursive Windows del"),
    (re.compile(r"\brmdir\s+/s", re.IGNORECASE), "Recursive Windows rmdir /s"),
    (re.compile(r"\b(?:format|diskpart|bcdedit|mkfs)\b", re.IGNORECASE), "Disk/boot-level destructive command"),
    (re.compile(r"\b(?:shutdown|stop-computer|restart-computer)\b", re.IGNORECASE), "System power-state command"),
    (re.compile(r"\breg\s+delete\b", re.IGNORECASE), "Windows Registry deletion"),
    (re.compile(r"shutil\.rmtree\s*\(\s*['\"](?:/|[a-zA-Z]:\\)['\"]", re.IGNORECASE), "Root directory rmtree"),
    (re.compile(r"\b(?:iex|invoke-expression)\b[^\n]*(?:irm|invoke-webrequest|http)", re.IGNORECASE), "Remote script download & execute"),
]


class CodeAgentPolicyError(PermissionError):
    """Raised when unconfirmed code violates the CodeAgent safety policy."""


class CodeAgent:
    """
    Executes bounded, policy-guarded Python or PowerShell snippets for data,
    file inspection, and automation tasks when CLI/UIA tools are insufficient.
    """

    MAX_TIMEOUT_SECONDS = 120.0
    DEFAULT_TIMEOUT_SECONDS = 30.0
    MAX_OUTPUT_CHARS = 8000

    def check_policy(self, code: str, *, confirmed: bool = False) -> tuple[bool, str | None]:
        """Return (allowed, reason). Destructive commands require explicit confirmation."""
        if not (code or "").strip():
            return False, "Empty code payload is not allowed."
        if confirmed:
            return True, None
        for pattern, reason in _DESTRUCTIVE_PATTERNS:
            if pattern.search(code):
                return False, f"Blocked by CodeAgent policy without confirmation: {reason}"
        return True, None

    async def execute(
        self,
        *,
        language: Literal["python", "powershell"] = "python",
        code: str,
        timeout_seconds: float | None = None,
        confirmed: bool = False,
        cwd: str | None = None,
    ) -> dict[str, Any]:
        allowed, reason = self.check_policy(code, confirmed=confirmed)
        if not allowed:
            return {
                "ok": False,
                "blocked": True,
                "reason": reason,
                "language": language,
                "returncode": -1,
                "stdout": "",
                "stderr": reason or "Blocked by policy",
                "duration_ms": 0.0,
            }

        timeout = min(
            float(timeout_seconds or self.DEFAULT_TIMEOUT_SECONDS),
            self.MAX_TIMEOUT_SECONDS,
        )
        timeout = max(0.5, timeout)

        if language == "python":
            cmd = [sys.executable, "-c", code]
        elif language == "powershell":
            cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command", code]
        else:
            return {
                "ok": False,
                "blocked": True,
                "reason": f"Unsupported language: {language}",
                "language": language,
                "returncode": -1,
                "stdout": "",
                "stderr": f"Unsupported language: {language}",
                "duration_ms": 0.0,
            }

        t0 = time.perf_counter()
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
            duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return {
                "ok": False,
                "blocked": False,
                "language": language,
                "returncode": -1,
                "stdout": "",
                "stderr": f"CodeAgent execution timed out after {timeout:.1f}s",
                "duration_ms": duration_ms,
            }

        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        stdout_raw = stdout_b.decode("utf-8", errors="replace")[: self.MAX_OUTPUT_CHARS]
        stderr_raw = stderr_b.decode("utf-8", errors="replace")[: self.MAX_OUTPUT_CHARS]
        stdout_clean, _ = mask_secrets(stdout_raw)
        stderr_clean, _ = mask_secrets(stderr_raw)

        return {
            "ok": proc.returncode == 0,
            "blocked": False,
            "language": language,
            "returncode": proc.returncode,
            "stdout": stdout_clean.strip(),
            "stderr": stderr_clean.strip(),
            "duration_ms": duration_ms,
        }
