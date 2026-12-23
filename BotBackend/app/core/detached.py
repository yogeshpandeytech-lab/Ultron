"""Start a helper program (Docker Desktop, Ollama) so it keeps running after the backend stops.

A plain child process dies with the backend: closing the backend's terminal ends its whole process tree,
and Docker Desktop went with it (and Redis inside Docker, losing the live memory). On Windows the program
is therefore started by the WMI service (Win32_Process.Create), so its parent is that service, not the
backend. If WMI fails, it is started as a normal child and may still stop with the backend.
"""
from __future__ import annotations

import logging
import subprocess
import sys

logger = logging.getLogger(__name__)

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _quote(arg: str) -> str:
    return f'"{arg}"' if " " in arg else arg


def start_detached(args: list[str]) -> None:
    """Start `args` without a window and without tying it to this process's lifetime."""
    if sys.platform == "win32" and _start_with_wmi(" ".join(_quote(a) for a in args)):
        return
    logger.warning("Starting %s as a child of the backend; it may stop when the backend stops", args[0])
    subprocess.Popen(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=_NO_WINDOW | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )


def _start_with_wmi(command_line: str) -> bool:
    # ShowWindow 0 = hidden. The command line is passed as data (single quotes doubled), never as code.
    literal = command_line.replace("'", "''")
    script = (
        "$si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ShowWindow=[uint16]0};"
        f"$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{{CommandLine='{literal}'; ProcessStartupInformation=$si}};"
        "exit $r.ReturnValue"
    )
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, timeout=30, creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0
