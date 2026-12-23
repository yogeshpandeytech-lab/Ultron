"""Start the ULTRON backend: the one entry point for the terminal, the desktop app and a packed .exe.

    .venv\\Scripts\\python.exe run_backend.py            # same as: uvicorn app.main:app --host 127.0.0.1 --port 8000
    .venv\\Scripts\\python.exe run_backend.py --port 8001

Why a file and not only the uvicorn command:
- The backend reads .env, data/qdrant and app/models by paths relative to its own folder. This file moves into that
  folder first, so it works from any starting folder (the desktop app starts it from its own folder).
- A packed .exe (PyInstaller) cannot run "uvicorn app.main:app"; it runs this file.
- If the port is already taken it says so and stops, instead of a long traceback.
- SQL Server LocalDB stops by itself when idle, and its client cannot always wake it: this file starts it first.
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path


def backend_folder() -> Path:
    """Folder holding .env, data/ and app/models.

    ULTRON_HOME wins when set: a packed .exe can then use the models and data of an existing BotBackend folder
    (or another drive) instead of carrying copies of them. Otherwise: the .exe's folder, or this file's folder.
    """
    if os.environ.get("ULTRON_HOME"):
        return Path(os.environ["ULTRON_HOME"]).resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _stop_orphan_localdb(name: str) -> None:
    """End a sqlservr.exe left running for this LocalDB instance while LocalDB itself says "Stopped".

    Such a process holds the database files, so `sqllocaldb start` fails ("SQL Server process failed to start").
    Only a sqlservr.exe whose command line names this instance's own folder is ended."""
    folder = f"Local DB\\Instances\\{name}\\"
    script = (
        "Get-CimInstance Win32_Process -Filter \"Name='sqlservr.exe'\" | "
        f"Where-Object {{ $_.CommandLine -like '*{folder}*' }} | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force; $_.ProcessId }"
    )
    ended = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=60)
    if ended.stdout.strip():
        print(f"Ended an old SQL Server process for LocalDB '{name}' (pid {ended.stdout.split()}).")


def _open_localdb_pipe() -> str:
    """The pipe of a LocalDB SQL process that is already serving (np:\\\\.\\pipe\\LOCALDB#...\\tsql\\query), or ""."""
    try:
        pipes = [p for p in os.listdir("\\\\.\\pipe\\") if p.upper().startswith("LOCALDB#") and p.lower().endswith("tsql\\query")]
    except OSError:
        return ""
    return f"np:\\\\.\\pipe\\{pipes[0]}" if len(pipes) == 1 else ""


def start_local_database() -> None:
    """Make the SQL Server LocalDB in .env (MSSQL_SERVER=(localdb)\\Name) run, and connect to it by its pipe.

    ODBC Driver 17 does not always find a LocalDB 2025 instance by name: when the instance shows "Stopped" it
    starts a second SQL process and still fails to log in. So this starts the instance itself and gives the
    backend the instance's pipe (MSSQL_SERVER=np:...), which needs no lookup. Restart the backend if LocalDB
    was stopped meanwhile (the pipe changes on every start)."""
    server = os.environ.get("MSSQL_SERVER", "")
    if not server and Path(".env").is_file():
        for line in Path(".env").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("MSSQL_SERVER="):
                server = line.split("=", 1)[1].strip().strip('"')
    if not server.lower().startswith("(localdb)\\") or not shutil.which("sqllocaldb"):
        return
    name = server.split("\\", 1)[1]

    def info() -> str:
        return subprocess.run(["sqllocaldb", "info", name], capture_output=True, text=True, timeout=30).stdout

    running_pipe = _open_localdb_pipe()
    if running_pipe:
        # LocalDB can say "Stopped" while its SQL process runs and serves its pipe: use that pipe, end nothing.
        os.environ["MSSQL_SERVER"] = running_pipe
        return
    if "Running" not in info():
        _stop_orphan_localdb(name)
        started = subprocess.run(["sqllocaldb", "start", name], capture_output=True, text=True, timeout=120)
        if started.returncode != 0:
            print(
                f"SQL Server LocalDB '{name}' did not start ({started.stdout.strip() or started.stderr.strip()}). "
                "Contacts and chat history will not be saved until it runs."
            )
            return
    pipe = next((line.split(":", 1)[1].strip() for line in info().splitlines() if line.startswith("Instance pipe name:")), "")
    if pipe:
        os.environ["MSSQL_SERVER"] = pipe  # read by app.config instead of the (localdb) name in .env


def port_is_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex((host, port)) != 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Start the ULTRON backend.")
    parser.add_argument("--host", default="127.0.0.1", help="Keep 127.0.0.1 so only this PC can reach it.")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    folder = backend_folder()
    os.chdir(folder)
    sys.path.insert(0, str(folder))

    if not port_is_free(args.host, args.port):
        print(f"Port {args.port} is already in use: the ULTRON backend may already be running. Nothing started.")
        return 2

    start_local_database()

    import uvicorn

    uvicorn.run("app.main:app", host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
