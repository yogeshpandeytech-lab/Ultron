"""Native Workspace & Google CLI Connector Bridge for ULTRON.

Connects installed CLI connectors (``gcalendar``, ``gmail``) and ``GoogleSyncStore``
directly into ULTRON's Unified Capability Catalog so the LLM can read/sync Google
Calendar and Gmail without leaving the Nexus orchestrator.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from typing import Any

from app.core.sanitizer import mask_secrets
from app.services.google_sync_service import GoogleSyncStore


async def _run_cli(binary: str, args: list[str], timeout_s: float = 20.0) -> tuple[int, str, str]:
    exe = shutil.which(binary)
    if not exe:
        return 127, "", f"{binary} CLI is not installed or not on PATH."
    proc = await asyncio.create_subprocess_exec(
        exe,
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except asyncio.TimeoutError:
        proc.kill()
        return 124, "", f"{binary} timed out after {timeout_s}s."
    out_text, _ = mask_secrets(stdout_b.decode("utf-8", errors="replace").strip())
    err_text, _ = mask_secrets(stderr_b.decode("utf-8", errors="replace").strip())
    return int(proc.returncode or 0), out_text, err_text


async def exec_gcalendar_events(params: dict[str, Any]) -> dict[str, Any]:
    args = ["readonly", "events", "--json"]
    date_str = str(params.get("date") or "").strip()
    if date_str:
        args += ["--date", date_str]
    max_n = int(params.get("max") or 20)
    args += ["--max", str(max(1, min(100, max_n)))]
    code, out, err = await _run_cli("gcalendar", args)
    if code != 0:
        return {"ok": False, "error": err or out or f"gcalendar exited with {code}"}
    try:
        events = json.loads(out) if out else []
    except json.JSONDecodeError:
        events = out
    return {"ok": True, "events": events, "count": len(events) if isinstance(events, list) else 0}


async def exec_gcalendar_create(params: dict[str, Any]) -> dict[str, Any]:
    title = str(params.get("title") or "").strip()
    start = str(params.get("start") or "").strip()
    end = str(params.get("end") or "").strip()
    if not title or not start or not end:
        return {"ok": False, "error": "title, start, and end (RFC3339) are required."}
    args = ["mutate", "create", "--title", title, "--start", start, "--end", end, "--json"]
    desc = str(params.get("description") or "").strip()
    if desc:
        args += ["--description", desc]
    code, out, err = await _run_cli("gcalendar", args)
    if code != 0:
        return {"ok": False, "error": err or out or f"gcalendar create exited with {code}"}
    return {"ok": True, "result": out}


async def exec_gmail_search(params: dict[str, Any]) -> dict[str, Any]:
    query = str(params.get("query") or "in:inbox").strip()
    max_n = int(params.get("max") or 10)
    args = ["readonly", "search", query, "--max", str(max(1, min(50, max_n))), "--json"]
    code, out, err = await _run_cli("gmail", args)
    if code != 0:
        msg = err or out or f"gmail exited with {code}"
        if "needs authentication" in msg.lower() or "not signed in" in msg.lower():
            return {"ok": False, "auth_required": True, "error": "Gmail plugin requires user sign-in in Plugins Manager."}
        return {"ok": False, "error": msg}
    try:
        messages = json.loads(out) if out else []
    except json.JSONDecodeError:
        messages = out
    return {"ok": True, "messages": messages}


async def exec_google_sync(_params: dict[str, Any]) -> dict[str, Any]:
    c_code, c_out, c_err = await _run_cli("gcalendar", ["readonly", "calendars", "--json"])
    if c_code != 0:
        return {"ok": False, "error": c_err or c_out or "Failed to list calendars"}
    e_code, e_out, e_err = await _run_cli(
        "gcalendar",
        ["readonly", "events", "--start", "2020-01-01T00:00:00Z", "--end", "2030-01-01T00:00:00Z", "--max", "100", "--json"],
    )
    if e_code != 0:
        return {"ok": False, "error": e_err or e_out or "Failed to list events"}
    calendars = json.loads(c_out) if c_out else []
    events = json.loads(e_out) if e_out else []
    store = GoogleSyncStore()
    counts = store.ingest_calendar_snapshot(calendars, events)
    m_code, m_out, _ = await _run_cli("gmail", ["readonly", "read", "in:inbox", "--max", "25", "--json"])
    if m_code == 0 and m_out:
        try:
            msgs = json.loads(m_out)
            if isinstance(msgs, list):
                counts["emails"] = store.ingest_gmail_messages(msgs)
        except json.JSONDecodeError:
            pass
    return {"ok": True, "synced": counts}
