"""Google services ULTRON can use once the owner connected Google (google_account.py).

Each `exec_*` function is a task-loop tool (registered in nexus/application/registry.py). It takes
the tool's parameters as keywords (how the registry calls it) or as one dict. Each returns {"ok": True, ...} or {"ok": False, "error": ...};
"auth_required": True means: ask the owner to connect Google in Settings.

Reading is free. Sending mail, and changing the calendar or tasks, are registered as needing the
owner's approval, so the task loop asks first.
"""

from __future__ import annotations

import base64
import logging
import re
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any

import httpx

from app.services import google_account

logger = logging.getLogger(__name__)

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
CALENDAR = "https://www.googleapis.com/calendar/v3/calendars/primary"
DRIVE = "https://www.googleapis.com/drive/v3"
SHEETS = "https://sheets.googleapis.com/v4/spreadsheets"
PEOPLE = "https://people.googleapis.com/v1"
TASKS = "https://tasks.googleapis.com/tasks/v1"
MAX_TEXT = 6000
_API_OFF = re.compile(r"(\w[\w ]+ API) has not been used in project \d+ before or it is disabled")  # longest mail body / document text handed to the model


async def _call(method: str, url: str, **kwargs: Any) -> Any:
    token = await google_account.access_token()
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.request(method, url, headers={"Authorization": f"Bearer {token}"}, **kwargs)
    if resp.status_code == 403 and "insufficient" in resp.text.lower():
        raise google_account.GoogleNotConnected("Google did not give this permission. Connect Google again in Settings.")
    resp.raise_for_status()
    return resp.json() if resp.content and "json" in resp.headers.get("content-type", "") else resp.text


def _tool(fn):
    """Turn errors into the {"ok": False} shape the task loop understands."""
    async def run(params: dict[str, Any] | None = None, **named: Any) -> dict[str, Any]:
        # The registry calls handler(**params); tests and the Gmail watcher pass one dict.
        try:
            return {"ok": True, **await fn({**(params or {}), **named})}
        except google_account.GoogleNotConnected as exc:
            return {"ok": False, "auth_required": True, "error": str(exc)}
        except httpx.HTTPStatusError as exc:
            off = _API_OFF.search(exc.response.text)
            if off:  # the API is not turned on in the owner's Google Cloud project
                return {"ok": False, "error": f"{off.group(1)} is turned off. Turn it on in Google Cloud Console > "
                                              f"APIs & Services > Library (search \"{off.group(1)}\", press Enable)."}
            return {"ok": False, "error": f"Google answered {exc.response.status_code}: {exc.response.text[:300]}"}
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    run.__name__ = fn.__name__
    run.__doc__ = fn.__doc__
    return run


def _limit(n: Any, default: int, top: int) -> int:
    try:
        return max(1, min(top, int(n or default)))
    except (TypeError, ValueError):
        return default


# --- Gmail ---------------------------------------------------------------------------------------

def _headers(payload: dict[str, Any]) -> dict[str, str]:
    return {h["name"].lower(): h["value"] for h in payload.get("headers", [])}


def _body_text(payload: dict[str, Any]) -> str:
    """The plain-text part of a mail (HTML tags removed when there is only HTML)."""
    parts, plain, html_text = [payload], "", ""
    while parts:
        part = parts.pop()
        parts.extend(part.get("parts", []))
        data = part.get("body", {}).get("data")
        if not data:
            continue
        text = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")
        if part.get("mimeType") == "text/plain":
            plain += text
        elif part.get("mimeType") == "text/html":
            html_text += text
    if not plain and html_text:
        import re

        plain = re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", html_text))
        plain = re.sub(r"\s+", " ", plain)
    return plain.strip()[:MAX_TEXT]


async def list_mail(query: str, max_results: int) -> list[dict[str, Any]]:
    """Messages matching a Gmail search, with sender, subject, date and a short snippet."""
    found = await _call("GET", f"{GMAIL}/messages", params={"q": query, "maxResults": max_results})
    out = []
    for item in found.get("messages", []):
        msg = await _call("GET", f"{GMAIL}/messages/{item['id']}", params={
            "format": "metadata", "metadataHeaders": ["From", "Subject", "Date"],
        })
        head = _headers(msg.get("payload", {}))
        out.append({
            "id": msg["id"], "thread_id": msg.get("threadId"), "from": head.get("from", ""),
            "subject": head.get("subject", ""), "date": head.get("date", ""), "snippet": msg.get("snippet", ""),
            "unread": "UNREAD" in msg.get("labelIds", []),
        })
    return out


@_tool
async def exec_gmail_search(params: dict[str, Any]) -> dict[str, Any]:
    """Search mail. `query` uses Gmail search words (from:, is:unread, newer_than:2d, subject:)."""
    messages = await list_mail(str(params.get("query") or "in:inbox"), _limit(params.get("max"), 10, 25))
    return {"messages": messages, "count": len(messages)}


@_tool
async def exec_gmail_read(params: dict[str, Any]) -> dict[str, Any]:
    msg = await _call("GET", f"{GMAIL}/messages/{params['id']}", params={"format": "full"})
    head = _headers(msg.get("payload", {}))
    return {
        "id": msg["id"], "thread_id": msg.get("threadId"), "from": head.get("from", ""), "to": head.get("to", ""),
        "subject": head.get("subject", ""), "date": head.get("date", ""), "text": _body_text(msg.get("payload", {})),
    }


def _raw_mail(to: str, subject: str, body: str, thread_head: dict[str, str] | None = None) -> str:
    mail = EmailMessage()
    mail["To"], mail["Subject"] = to, subject
    if thread_head and thread_head.get("message-id"):  # so Gmail shows it as a reply in the same thread
        mail["In-Reply-To"] = mail["References"] = thread_head["message-id"]
    mail.set_content(body)
    return base64.urlsafe_b64encode(mail.as_bytes()).decode("ascii")


async def _mail_payload(params: dict[str, Any]) -> dict[str, Any]:
    thread_head, thread_id = None, None
    if params.get("reply_to_id"):
        original = await _call("GET", f"{GMAIL}/messages/{params['reply_to_id']}", params={
            "format": "metadata", "metadataHeaders": ["Message-ID", "From", "Subject"],
        })
        thread_head, thread_id = _headers(original.get("payload", {})), original.get("threadId")
    to = str(params.get("to") or (thread_head or {}).get("from", ""))
    subject = str(params.get("subject") or "")
    if thread_head and not subject:
        old = thread_head.get("subject", "")
        subject = old if old.lower().startswith("re:") else f"Re: {old}"
    if not to:
        raise ValueError("Who should get this mail? Give 'to' or 'reply_to_id'.")
    from app.services.on_behalf import sign  # the person learns the mail comes from the owner's assistant

    message: dict[str, Any] = {"raw": _raw_mail(to, subject, sign(str(params.get("body") or "")), thread_head)}
    if thread_id:
        message["threadId"] = thread_id
    return message


@_tool
async def exec_gmail_draft(params: dict[str, Any]) -> dict[str, Any]:
    """Save a draft in Gmail (nothing is sent)."""
    draft = await _call("POST", f"{GMAIL}/drafts", json={"message": await _mail_payload(params)})
    return {"draft_id": draft.get("id"), "saved": True}


@_tool
async def exec_gmail_send(params: dict[str, Any]) -> dict[str, Any]:
    sent = await _call("POST", f"{GMAIL}/messages/send", json=await _mail_payload(params))
    return {"message_id": sent.get("id"), "sent": True}


# --- Calendar ------------------------------------------------------------------------------------

@_tool
async def exec_calendar_events(params: dict[str, Any]) -> dict[str, Any]:
    """Events from `date` (YYYY-MM-DD, default today) for `days` days (default 1)."""
    tz = datetime.now().astimezone().tzinfo
    day = datetime.fromisoformat(str(params["date"])) if params.get("date") else datetime.now()
    start = day.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=tz)
    end = start + timedelta(days=_limit(params.get("days"), 1, 31))
    data = await _call("GET", f"{CALENDAR}/events", params={
        "timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true",
        "orderBy": "startTime", "maxResults": _limit(params.get("max"), 25, 100),
    })
    events = [{
        "id": e.get("id"), "title": e.get("summary", "(no title)"),
        "start": e.get("start", {}).get("dateTime") or e.get("start", {}).get("date"),
        "end": e.get("end", {}).get("dateTime") or e.get("end", {}).get("date"),
        "where": e.get("location", ""), "link": e.get("hangoutLink", ""),
    } for e in data.get("items", [])]
    return {"events": events, "count": len(events)}


@_tool
async def exec_calendar_create(params: dict[str, Any]) -> dict[str, Any]:
    event = {"summary": params["title"], "start": {"dateTime": params["start"]}, "end": {"dateTime": params["end"]}}
    if params.get("description"):
        event["description"] = params["description"]
    if params.get("attendees"):
        event["attendees"] = [{"email": a} for a in params["attendees"]]
    made = await _call("POST", f"{CALENDAR}/events", json=event)
    return {"event_id": made.get("id"), "link": made.get("htmlLink", "")}


# --- Drive, Docs, Sheets -------------------------------------------------------------------------

@_tool
async def exec_drive_search(params: dict[str, Any]) -> dict[str, Any]:
    words = str(params.get("query") or "").replace("\\", "").replace("'", "\\'")
    data = await _call("GET", f"{DRIVE}/files", params={
        "q": f"(name contains '{words}' or fullText contains '{words}') and trashed = false",
        "pageSize": _limit(params.get("max"), 10, 50), "orderBy": "modifiedTime desc",
        "fields": "files(id,name,mimeType,modifiedTime,webViewLink)",
    })
    return {"files": data.get("files", [])}


@_tool
async def exec_docs_read(params: dict[str, Any]) -> dict[str, Any]:
    """Text of a Google Doc (or Slides) by its Drive file id."""
    text = await _call("GET", f"{DRIVE}/files/{params['id']}/export", params={"mimeType": "text/plain"})
    return {"text": str(text)[:MAX_TEXT], "cut": len(str(text)) > MAX_TEXT}


@_tool
async def exec_sheets_read(params: dict[str, Any]) -> dict[str, Any]:
    cell_range = str(params.get("range") or "A1:Z200")
    data = await _call("GET", f"{SHEETS}/{params['id']}/values/{cell_range}")
    return {"range": data.get("range"), "rows": data.get("values", [])[:200]}


# --- Contacts and Tasks --------------------------------------------------------------------------

@_tool
async def exec_contacts_search(params: dict[str, Any]) -> dict[str, Any]:
    data = await _call("GET", f"{PEOPLE}/people:searchContacts", params={
        "query": str(params.get("query") or ""), "readMask": "names,emailAddresses,phoneNumbers",
        "pageSize": _limit(params.get("max"), 10, 30),
    })
    people = []
    for r in data.get("results", []):
        p = r.get("person", {})
        people.append({
            "name": (p.get("names") or [{}])[0].get("displayName", ""),
            "emails": [e.get("value") for e in p.get("emailAddresses", [])],
            "phones": [n.get("value") for n in p.get("phoneNumbers", [])],
        })
    return {"people": people}


async def _first_task_list() -> str:
    lists = await _call("GET", f"{TASKS}/users/@me/lists", params={"maxResults": 10})
    if not lists.get("items"):
        raise ValueError("This Google account has no task list.")
    return lists["items"][0]["id"]


@_tool
async def exec_tasks_list(params: dict[str, Any]) -> dict[str, Any]:
    data = await _call("GET", f"{TASKS}/lists/{await _first_task_list()}/tasks", params={
        "showCompleted": "false", "maxResults": _limit(params.get("max"), 20, 100),
    })
    return {"tasks": [{"id": t["id"], "title": t.get("title", ""), "due": t.get("due", "")} for t in data.get("items", [])]}


@_tool
async def exec_tasks_add(params: dict[str, Any]) -> dict[str, Any]:
    task: dict[str, Any] = {"title": params["title"]}
    if params.get("due"):  # YYYY-MM-DD
        task["due"] = datetime.fromisoformat(str(params["due"])).replace(tzinfo=timezone.utc).isoformat()
    if params.get("notes"):
        task["notes"] = params["notes"]
    made = await _call("POST", f"{TASKS}/lists/{await _first_task_list()}/tasks", json=task)
    return {"task_id": made.get("id")}
