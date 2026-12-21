"""Watch the laptop on the owner's order: remember what happened, say it, and answer "kya hua?".

Off until the owner says so. Nothing is polled for it: notifications come from the watcher that already runs,
windows and taskbar flashes from Windows itself. No model is used, and nothing is ever sent from here.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import deque
from pathlib import Path
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

_STATE_FILE = Path(__file__).resolve().parents[2] / "data" / "laptop_watch.json"
SAY_AGAIN_S = 20.0  # per app, so a busy chat is not read out message by message
ORDER_VALID_S = 30 * 60.0  # "jawab bhej do" means something heard recently

# Windows parts and ULTRON itself: their windows are no news.
_QUIET = {
    "ultron-desktop-client", "explorer", "cmd", "powershell", "conhost", "windowsterminal", "openconsole",
    "shellexperiencehost", "startmenuexperiencehost", "searchhost", "textinputhost", "applicationframehost",
    "lockapp", "msedgewebview2", "python", "node", "dwm", "sihost", "",
}
_NAMES = {"ms-teams": "Microsoft Teams", "msedge": "Edge", "code": "VS Code", "winword": "Word", "olk": "Outlook"}

_events: deque[dict[str, Any]] = deque(maxlen=60)
_last_said: dict[str, float] = {}
_announced: dict[str, Any] = {}
_told_until = 0.0

_LAPTOP = r"(?:(?:mere\s+|मेरे\s+)?(?:laptop|computer|pc|system|लैपटॉप|कंप्यूटर|सिस्टम)\s+(?:par|pe|per|ki|ko|mein|me|पर|पे|की|को|में)\s+)?"
_OFF = re.compile(
    rf"^{_LAPTOP}(?:nazar|najar|नज़र|नजर)\s+(?:rakhna\s+(?:band|bandh)\s+(?:karo|kar\s*do)|mat\s+rakho|hata\s*(?:o|do)"
    r"|रखना\s+बंद\s+(?:करो|कर\s+दो)|मत\s+रखो|हटाओ|हटा\s+दो)[.!।]*$|^stop\s+watching(?:\s+(?:my|the)\s+laptop)?[.!]*$", re.I)
_ON = re.compile(
    rf"^{_LAPTOP}(?:nazar|najar|नज़र|नजर)\s+(?:rakho|rakhna|rakhiye|rakhna\s+shuru\s+(?:karo|kar\s*do)"
    r"|रखो|रखना|रखिए|रखना\s+शुरू\s+(?:करो|कर\s+दो))[.!।]*$|^(?:start\s+watching|watch)\s+(?:my|the)\s+laptop[.!]*$", re.I)
_REPORT = re.compile(
    rf"^(?:{_LAPTOP}(?:abhi\s+|ab\s+tak\s+|अभी\s+|अब\s+तक\s+)?(?:kya|क्या)(?:\s*[- ]?\s*(?:kya|क्या))?\s+(?:hua|huaa|naya\s+hai|naya\s+hua|halchal\s+hai|halchal\s+hui|हुआ|नया\s+है|हलचल\s+है|हलचल\s+हुई)"
    r"(?:\s+(?:hai|है))?(?:\s+(?:laptop|लैपटॉप)\s+(?:par|pe|mein|पर|पे|में))?"
    r"|(?:koi|कोई)\s+(?:nayi\s+|नई\s+)?(?:notification|message|नोटिफिकेशन|मैसेज)\s+(?:aaya|aayi|aya|ayi|आया|आई)(?:\s+(?:hai|kya|है|क्या))*"
    r"|what(?:'s|\s+is)\s+new(?:\s+on\s+my\s+laptop)?|what\s+happened\s+on\s+my\s+laptop)[?.!।]*$", re.I)
_READ = re.compile(r"^(?:(?:mujhe\s+|मुझे\s+)?(?:wo\s+|woh\s+|वो\s+)?(?:jawab|reply|draft|message|जवाब|रिप्लाई|मैसेज)\s+(?:sunao|suna\s*do|padho|padh\s*do|सुनाओ|सुना\s+दो|पढ़ो|पढ़\s+दो))[.!।]*$", re.I)
_SEND = re.compile(
    r"^(?:(?:haan|han|ok|theek\s+hai|हाँ|हां|ठीक\s+है)[, ]+)?(?:wo\s+|woh\s+|yeh\s+|ye\s+|वो\s+|यह\s+|ये\s+)?"
    r"(?:(?:jawab|reply|draft|जवाब|रिप्लाई)\s+(?:bhej\s*(?:o|do|dijiye)|भेजो|भेज\s+दो)|send\s+(?:the|that|this)\s+(?:reply|draft))[.!।]*$", re.I)


def match_watch(text: str) -> str | None:
    """"laptop par nazar rakho" -> "on"; also "off", "report" and "read"."""
    clean = " ".join((text or "").split())
    return next((mode for mode, rx in (("off", _OFF), ("on", _ON), ("report", _REPORT), ("read", _READ)) if rx.match(clean)), None)


def is_on() -> bool:
    try:
        return bool(json.loads(_STATE_FILE.read_text(encoding="utf-8")).get("on"))
    except (OSError, ValueError, AttributeError):
        return False


def _set(on: bool) -> None:
    _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    _STATE_FILE.write_text(json.dumps({"on": on}), encoding="utf-8")


def expand_order(text: str) -> str:
    """"Jawab bhej do" -> the full task for the reply ULTRON spoke about. Sending still asks for approval."""
    if not _SEND.match(" ".join((text or "").split())):
        return text
    draft = _announced
    if not draft or time.time() - draft["at"] > ORDER_VALID_S:
        return text
    return f'Open {draft["app"]}, find chat or message from "{draft["sender"]}", type and send this reply: {draft["reply"]}'


def _remember(app: str, kind: str, title: str = "", body: str = "") -> None:
    _events.append({"at": time.time(), "app": app, "kind": kind, "title": title, "body": body})


def _may_say(app: str, now: float | None = None) -> bool:
    now = time.monotonic() if now is None else now
    if now - _last_said.get(app, -1e9) < SAY_AGAIN_S:
        return False
    _last_said[app] = now
    return True


def on_notification(item: dict[str, Any], draft: dict[str, Any] | None) -> str | None:
    """Remember a notification; the sentence to say when it matters, else None. The message itself is not read out."""
    if not is_on():
        return None
    app, sender = str(item.get("app") or "Windows"), str(item.get("title") or "")
    _remember(app, "message", sender, str(item.get("body") or ""))
    if not draft:
        return None
    if not _may_say(app):
        return None
    _announced.clear()
    _announced.update(at=time.time(), app=app, sender=sender, reply=str(draft.get("draft_reply") or ""))
    return f"{app} पर {sender or 'किसी'} का मैसेज आया है। मैंने जवाब तैयार किया है। सुनना हो तो बोलिए, जवाब सुनाओ।"


def on_window_events(found: list[tuple[str, str]]) -> None:
    """(kind, process) from Windows: "opened", "closed" or "attention" (its taskbar button flashes)."""
    for kind, process in found:
        key = process.lower().removesuffix(".exe")
        if key in _QUIET:
            continue
        app = _NAMES.get(key, key.capitalize())
        last = next((e for e in reversed(_events) if e["app"] == app and e["kind"] == kind), None)
        if last is None or time.time() - last["at"] > 30:
            _remember(app, kind)


_KINDS = {"opened": "khula", "closed": "band hua", "attention": "mein kuch naya hai (taskbar par chamka)"}


def command(mode: str) -> dict[str, Any]:
    global _told_until
    if mode == "on":
        _events.clear()
        _told_until = time.time()
        _set(True)
        return {"ok": True, "summary": "Theek hai, ab laptop par nazar rakh raha hoon. Zaroori message aate hi bataunga. Poochna ho toh boliye: kya hua?"}
    if mode == "off":
        _set(False)
        _events.clear()
        _announced.clear()
        return {"ok": True, "summary": "Theek hai, nazar rakhna band kar diya."}
    if mode == "read":
        if not _announced:
            return {"ok": True, "summary": "Abhi koi taiyar jawab nahi hai."}
        return {"ok": True, "summary": f"{_announced['sender']} ke liye jawab: {_announced['reply']} Bhejna ho toh boliye: jawab bhej do."}
    if not is_on():
        return {"ok": True, "summary": "Abhi main laptop par nazar nahi rakh raha. Shuru karna ho toh boliye: laptop par nazar rakho."}
    new = [e for e in _events if e["at"] > _told_until]
    _told_until = time.time()
    if not new:
        return {"ok": True, "summary": "Pichhli baar ke baad kuch naya nahi hua."}
    lines = [f"{e['app']}: {e['title']}" + (f" - {e['body'][:120]}" if e["body"] else "") for e in new if e["kind"] == "message"][-5:]
    for kind, words in _KINDS.items():
        apps = list(dict.fromkeys(e["app"] for e in new if e["kind"] == kind))
        # A message already says why the app flashed.
        if kind == "attention":
            apps = [a for a in apps if not any(e["kind"] == "message" and e["app"] == a for e in new)]
        if apps:
            lines.append(f"{', '.join(apps[:6])} {words}")
    if not lines:
        return {"ok": True, "summary": "Pichhli baar ke baad kuch khaas nahi hua."}
    return {"ok": True, "summary": ". ".join(lines) + "."}


async def watch_windows(poll_s: float = 2.0) -> None:
    """Sort the events Windows already pushed to us; looks at nothing while the watch is off or nothing happened."""
    from app.nexus.infrastructure import window_events

    known: dict[int, str] | None = None
    last = 0.0
    while True:
        await asyncio.sleep(poll_s)
        try:
            if not is_on() or not window_events.is_listening():
                known = None
                continue
            events = [e for e in tuple(window_events._events) if e[0] > last]
            if known is not None and not events:
                continue
            if events:
                last = events[-1][0]
            now = {h: proc for h, (proc, _) in (await asyncio.to_thread(window_events._windows)).items()}
            if known is not None:
                before, after = set(known.values()), set(now.values())
                flashed = [now[h] for _, event, h in events if event == window_events.FLASH and h in now]
                on_window_events(
                    [("opened", p) for p in after - before] + [("closed", p) for p in before - after]
                    + [("attention", p) for p in dict.fromkeys(flashed)]
                )
            known = now
        except Exception as exc:
            logger.debug("Laptop watch skipped a round: %s", type(exc).__name__)


async def say(text: str, speak: Callable[[str], Awaitable[bytes]], busy: Callable[[str], bool]) -> None:
    """Speak on the desktop app of each signed-in user, unless a task of theirs is running."""
    from app.communication.websocket_manager import websocket_manager

    newest = {c.user_id: c for c in list(websocket_manager._connections.values())
              if c.user_id and c.channel == "nexus" and (c.platform or "").lower() == "desktop"}
    targets = [c for uid, c in newest.items() if not busy(uid)]
    if not targets:
        return
    audio = await speak(text)
    for conn in targets:
        # The app itself skips this sound in silent mode, while the user speaks, or while another sound plays.
        await websocket_manager.send_json(conn, {"type": "nexus.voice.progress", "text": text})
        await websocket_manager.send_bytes(conn, audio)
