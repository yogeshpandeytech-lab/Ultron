"""Where a Windows notification came from, and how to get back there to reply.

A notification in the Windows database (wpndatabase.db) carries:
- the sender's app id (`NotificationHandler.PrimaryId`), e.g. "Chrome" or "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App";
- the toast's `launch` value: what Windows hands back to that app when the notification is clicked.
  For a website notification Chrome/Edge put the browser profile and the site in it:
  "0|1|Default|Chrome|0|https://web.whatsapp.com/|n#..." (profile "Default", site web.whatsapp.com).

`parse_source` turns that into a `source` dict saved with the notification and its draft.
Replying (`reply_task`) then goes, in this order:
1. The exact path: click the notification again the way Windows would (`open_exact_path`), which opens the
   same chat in the same app / browser profile.
2. The app itself: the installed app that the site belongs to (web.whatsapp.com -> WhatsApp).
3. The web: the app's website (WhatsApp -> web.whatsapp.com) in the browser.
Steps 2 and 3 are written into the task for ULTRON, which checks the screen and moves on when a step fails.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

# Known chat services: the installed app name ULTRON can open, and the website of the same service.
SERVICES: list[dict] = [
    {"name": "WhatsApp", "app": "WhatsApp", "site": "https://web.whatsapp.com/", "match": ("whatsapp",)},
    {"name": "Microsoft Teams", "app": "Microsoft Teams", "site": "https://teams.microsoft.com/", "match": ("teams", "msteams")},
    {"name": "Telegram", "app": "Telegram", "site": "https://web.telegram.org/", "match": ("telegram",)},
    {"name": "Slack", "app": "Slack", "site": "https://app.slack.com/", "match": ("slack",)},
    {"name": "Discord", "app": "Discord", "site": "https://discord.com/app", "match": ("discord",)},
    {"name": "Outlook", "app": "Outlook", "site": "https://outlook.office.com/mail/", "match": ("outlook",)},
    {"name": "Gmail", "app": "", "site": "https://mail.google.com/", "match": ("mail.google", "gmail")},
    {"name": "Messenger", "app": "Messenger", "site": "https://www.messenger.com/", "match": ("messenger",)},
    {"name": "Instagram", "app": "Instagram", "site": "https://www.instagram.com/direct/inbox/", "match": ("instagram",)},
]

_BROWSERS = {"chrome": "Google Chrome", "msedge": "Microsoft Edge", "edge": "Microsoft Edge", "brave": "Brave"}
_BROWSER_EXE = {
    "Google Chrome": [r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
                      r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
                      r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"],
    "Microsoft Edge": [r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
                       r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"],
    "Brave": [r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
              r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"],
}
# App links that may be opened as they are. Anything else in `launch` is never run.
_SAFE_LINK_SCHEMES = ("msteams", "ms-teams", "whatsapp", "tg", "slack", "discord", "ms-phone")
_APP_ID_RE = re.compile(r"^[\w.\-]+![\w.\-]+$")  # a packaged app id such as Publisher.App_hash!App
_LAUNCH_RE = re.compile(r'<toast\b[^>]*\blaunch="([^"]*)"', re.I)
_ATTRIBUTION_RE = re.compile(r'<text\b[^>]*placement="attribution"[^>]*>([^<]*)<', re.I)


def service_for(*hints: str) -> dict | None:
    """The known service an app name or website belongs to, or None."""
    text = " ".join(h.lower() for h in hints if h)
    for service in SERVICES:
        if any(word in text for word in service["match"]):
            return service
    return None


_USER_DATA = {
    "Google Chrome": r"%LOCALAPPDATA%\Google\Chrome\User Data",
    "Microsoft Edge": r"%LOCALAPPDATA%\Microsoft\Edge\User Data",
    "Brave": r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\User Data",
}


def profile_info(browser: str, profile_dir: str) -> dict:
    """The browser's own name and signed-in email for a profile folder ("Profile 2" -> "Work", a@b.com).

    Read from the browser's "Local State" file, the list its profile picker shows. Empty when unknown."""
    root = _USER_DATA.get(browser)
    if not root or not profile_dir:
        return {}
    try:
        with open(os.path.join(os.path.expandvars(root), "Local State"), encoding="utf-8") as fh:
            info = json.load(fh).get("profile", {}).get("info_cache", {}).get(profile_dir) or {}
    except Exception:
        return {}
    return {"name": str(info.get("name") or "")[:80], "email": str(info.get("user_name") or "")[:120]}


def _browser_name(primary_id: str) -> str:
    low = primary_id.lower()
    return next((label for key, label in _BROWSERS.items() if key in low), "")


def parse_source(primary_id: str | None, payload_xml: str) -> dict:
    """Read where a notification came from. Never raises; unknown parts stay empty."""
    primary_id = (primary_id or "").strip()
    launch_match = _LAUNCH_RE.search(payload_xml or "")
    launch = (launch_match.group(1) if launch_match else "").replace("&amp;", "&")[:600]
    source = {"app_id": primary_id[:200], "launch": launch, "browser": "", "profile": "", "profile_name": "",
              "profile_email": "", "site": "", "link": ""}

    browser = _browser_name(primary_id)
    if browser:
        source["browser"] = browser
        parts = launch.split("|")
        if len(parts) >= 6:  # Chromium web notification: flags|flags|profile|...|origin|tag
            source["profile"] = parts[2][:80]
            url = next((p for p in parts if p.startswith(("https://", "http://"))), "")
            if url:
                parsed = urlparse(url)
                source["site"] = f"{parsed.scheme}://{parsed.netloc}/"
        if source["profile"]:
            found = profile_info(browser, source["profile"])
            source["profile_name"], source["profile_email"] = found.get("name", ""), found.get("email", "")
        if not source["site"]:
            attribution = _ATTRIBUTION_RE.search(payload_xml or "")
            host = (attribution.group(1).strip() if attribution else "").split()[0:1]
            if host and "." in host[0]:
                source["site"] = f"https://{host[0].strip('/')}/"
    elif launch.split(":", 1)[0].lower() in _SAFE_LINK_SCHEMES:
        source["link"] = launch
    return source


def describe(source: dict | None, app: str) -> str:
    """One line for people and for the task: where the notification came from."""
    source = source or {}
    if source.get("site"):
        where = f"{source['site']} in {source.get('browser') or 'the browser'}"
        if source.get("profile"):
            # The profile's own name is what the profile picker shows; the email stays on this laptop.
            label = source.get("profile_name") or source["profile"]
            where += f" (the profile named \"{label}\", folder \"{source['profile']}\")"
        return where
    return f"the {app} app"


def _browser_exe(browser: str) -> str | None:
    for raw in _BROWSER_EXE.get(browser, []):
        path = os.path.expandvars(raw)
        if os.path.isfile(path):
            return path
    found = shutil.which({"Google Chrome": "chrome", "Microsoft Edge": "msedge", "Brave": "brave"}.get(browser, ""))
    return found


def open_exact_path(source: dict | None) -> str:
    """Open the place the notification came from, as clicking it would. Returns what was done, or "".

    Runs on this laptop (the backend and the owner's desktop are the same machine). Nothing from the
    notification is passed to a shell: only fixed programs with the values as plain arguments.
    """
    if os.name != "nt" or not source:
        return ""
    try:
        if source.get("browser") and source.get("launch") and "|" in source["launch"]:
            exe = _browser_exe(source["browser"])
            if exe:
                # Chromium treats this like a click on its notification: the site opens the same chat.
                args = [exe, f"--notification-launch-id={source['launch']}"]
                subprocess.Popen(args, close_fds=True)  # noqa: S603 - fixed browser exe, value as one argument
                return f"clicked the notification again in {source['browser']}"
        if source.get("browser") and source.get("site") and source.get("profile"):
            exe = _browser_exe(source["browser"])
            if exe:
                # Open the site straight in the right profile, so no profile picker is needed.
                subprocess.Popen([exe, f"--profile-directory={source['profile']}", source["site"]], close_fds=True)  # noqa: S603
                return f"opened {source['site']} in the right {source['browser']} profile"
        if source.get("link"):
            os.startfile(source["link"])  # type: ignore[attr-defined]  # scheme checked in parse_source
            return "opened the app link from the notification"
        app_id = source.get("app_id") or ""
        if _APP_ID_RE.match(app_id):
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"], close_fds=True)  # noqa: S603
            return "opened the app that sent the notification"
    except Exception as exc:
        logger.info("Could not open the notification's own path: %s", type(exc).__name__)
    return ""


def route_steps(app: str, sender: str, source: dict | None, opened: str) -> list[str]:
    """The ways back to a chat, in order: the same place, the service's desktop app, its website."""
    source = source or {}
    if source.get("gmail_id"):  # found by the Gmail watcher through the owner's Google sign-in
        return [
            f"Answer through the Gmail tool, no screen needed: connector.gmail.send with "
            f"reply_to_id=\"{source['gmail_id']}\" (it replies in the same mail thread).",
            f"If that tool fails, open https://mail.google.com/ in the browser and reply to the mail from \"{sender}\".",
        ]
    service = service_for(app, source.get("site", ""), source.get("app_id", ""))
    came_from_website = bool(source.get("site"))
    steps = []
    if opened:
        steps.append(
            f"ULTRON already {opened}; the message came from {describe(source, app)}. "
            f"Look at the screen: if the chat with \"{sender}\" is open there, reply in it."
        )
    elif came_from_website:
        steps.append(f"Open {describe(source, app)} and open the chat with \"{sender}\".")
    if came_from_website and source.get("profile"):
        label = source.get("profile_name") or source["profile"]
        steps.append(
            f"Stay in the browser profile named \"{label}\". If a profile picker or another profile is in front, "
            f"choose \"{label}\", never another profile."
        )
    else:
        steps.append(f"Open {app} and open the chat with \"{sender}\".")
    if service and service["app"] and came_from_website:  # a desktop-app notification already opened the app
        steps.append(f"If that chat is not there, open the {service['app']} desktop app and find \"{sender}\" there.")
    if service and service["site"] and source.get("site") != service["site"]:
        steps.append(f"If the app is not installed or the chat is not found, open {service['site']} in the browser and find \"{sender}\".")
    if not service:
        steps.append(
            f"If the chat is not found, think which app or website \"{app}\" belongs to, try that app, "
            f"and if it is not installed search the web for its site and reply there."
        )
    return steps


def _numbered(steps: list[str]) -> str:
    return " ".join(f"{i}. {step}" for i, step in enumerate(steps, 1))


def reply_task(draft: dict, opened: str) -> str:
    """The order for ULTRON when the owner presses Send on an Inbox draft."""
    app = str(draft.get("app") or "the app")
    sender = str(draft.get("sender") or "")
    reply = str(draft.get("draft_reply") or "")
    steps = route_steps(app, sender, draft.get("source"), opened)
    return (
        f"Reply to a {app} notification from \"{sender}\". {_numbered(steps)} "
        f"Then type and send exactly this reply: {reply} "
        f"Check on screen that it was sent, and say where it was sent."
    )


_REPLY_WORDS = re.compile(r"\b(reply|replies|jawab|javab|message|msg|bhej\w*|send|likh\w*)\b|जवाब|रिप्लाई|मैसेज|भेज", re.I)


def find_notification_for_request(request: str, notifications: list[dict]) -> dict | None:
    """The newest notification whose sender the owner names in a reply order ("Vishal ko reply karo")."""
    if not _REPLY_WORDS.search(request or ""):
        return None
    words = {w.lower() for w in re.findall(r"[\w\u0900-\u097f]{3,}", request)}
    for item in notifications:  # newest first
        sender_words = [w.lower() for w in re.findall(r"[\w\u0900-\u097f]{3,}", str(item.get("title") or ""))]
        if sender_words and sender_words[0] in words:
            return item
    return None


def add_reply_route(request: str) -> str:
    """For a spoken or typed reply order, go back the way the person's notification came, as Send does."""
    try:
        from app.services.notification_drafts import get_inbox_state

        item = find_notification_for_request(request, get_inbox_state()["notifications"])
    except Exception as exc:
        logger.debug("No notification route for the request: %s", type(exc).__name__)
        return request
    if not item:
        return request
    opened = open_exact_path(item.get("source"))
    steps = route_steps(str(item.get("app") or "the app"), str(item.get("title") or ""), item.get("source"), opened)
    logger.info("Reply order matches a %s notification; route: %s", item.get("app"), "exact path opened" if opened else "app/web")
    return f"{request}\n\nWhere to reply (from the notification): {_numbered(steps)}"
