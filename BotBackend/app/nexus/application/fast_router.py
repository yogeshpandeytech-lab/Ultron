"""Fast deterministic intent router (<10ms) for simple OS/app/status/memory commands (ULT-105)."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote_plus

from app.services.laptop_watch import match_watch


@dataclass(frozen=True)
class FastIntentMatch:
    action: str
    parameters: dict[str, Any] = field(default_factory=dict)
    strategy: str = "fast_router"
    confidence: float = 1.0
    title: str = ""
    latency_ms: float = 0.0


# Queries containing multi-step / conditional / analytical clauses should ALWAYS go to the LLM.
_COMPLEX_CLAUSE_RE = re.compile(
    r"\b(?:and\s+then|and\s+|then\s+|after\s+|before\s+|if\s+|when\s+|unless\s+|because\s+|while\s+|"
    r"explain|describe|compare|summarize|analyze|write\s+a|create\s+a|how\s+to|why\s+|what\s+is\s+the\s+meaning)\b",
    re.IGNORECASE,
)

_OPEN_APP_RE = re.compile(
    r"^(?:please\s+)?(?:open|launch|start)\s+(?:the\s+)?(?P<app>[a-zA-Z0-9._+\- ]{1,40})(?:\s+app)?[.!?]*$",
    re.IGNORECASE,
)
_CLOSE_APP_RE = re.compile(
    r"^(?:please\s+)?(?:close|quit|exit|terminate)\s+(?:the\s+)?(?P<app>[a-zA-Z0-9._+\- ]{1,40})(?:\s+app)?[.!?]*$",
    re.IGNORECASE,
)
_SCREENSHOT_RE = re.compile(
    r"^(?:please\s+)?(?:take\s+a\s+|capture\s+(?:the\s+)?)?screenshot(?:\s+now)?[.!?]*$",
    re.IGNORECASE,
)
_LOCK_SCREEN_RE = re.compile(
    r"^(?:please\s+)?lock\s+(?:the\s+|my\s+)?(?:screen|pc|computer|workstation|laptop)[.!?]*$",
    re.IGNORECASE,
)
_SYSTEM_STATUS_RE = re.compile(
    r"^(?:check\s+|show\s+|get\s+)?(?:system\s+status|battery(?:\s+status|\s+level)?|pc\s+status)[.!?]*$",
    re.IGNORECASE,
)
_VOLUME_UP_RE = re.compile(
    r"^(?:turn\s+|volume\s+)?(?:volume\s+up|increase\s+(?:the\s+)?volume|louder)[.!?]*$",
    re.IGNORECASE,
)
_VOLUME_DOWN_RE = re.compile(
    r"^(?:turn\s+|volume\s+)?(?:volume\s+down|decrease\s+(?:the\s+)?volume|quieter|lower\s+(?:the\s+)?volume)[.!?]*$",
    re.IGNORECASE,
)
_VOLUME_MUTE_RE = re.compile(
    r"^(?:mute(?:\s+(?:the\s+)?(?:volume|audio|sound))?|unmute(?:\s+(?:the\s+)?(?:volume|audio|sound))?)[.!?]*$",
    re.IGNORECASE,
)
_VOLUME_SET_RE = re.compile(
    r"^(?:set\s+)?(?:the\s+)?volume\s+(?:to\s+)?(?P<level>\d{1,3})%?[.]*$",
    re.IGNORECASE,
)
_CLIPBOARD_GET_RE = re.compile(
    r"^(?:read\s+|get\s+|show\s+|what(?:'s| is)\s+in\s+(?:my\s+)?)?clipboard[.!?]*$",
    re.IGNORECASE,
)
_WEB_SEARCH_RE = re.compile(
    r"^(?:please\s+)?(?:search\s+(?:the\s+)?web\s+for|web\s+search|google(?:\s+for)?)\s+(?P<query>.{2,90})[.!?]*$",
    re.IGNORECASE,
)
_DEEP_SEARCH_EN_RE = re.compile(
    r"^(?:please\s+)?(?:do\s+(?:a\s+)?)?(?:deep\s+(?:web\s*)?(?:search|research)|research)\s+(?:(?:for|on|about|into)\s+)?"
    r"(?P<query>.{3,300}?)[.!?]*$",
    re.IGNORECASE,
)
_DEEP_SEARCH_HI_RE = re.compile(
    r"^(?P<query>.{3,300}?)\s+(?:(?:k[ei]?\s+)?ba+re\s+(?:me|mein|main|mai)\s+|(?:par|pe|pr|ka|ki|ke\s+liye)\s+)?"
    r"(?:(?:deep|gehri|gahri)\s+(?:web\s*)?(?:search|research|khoj)|research)\s+"
    r"(?:karo|kro|kar\s*do|kr\s*do|krdo|karke\s+batao|krke\s+btao|kar\s+ke\s+batao)[.!?]*$",
    re.IGNORECASE,
)
# "research X and mail it to Y" is more than a search, so the planner handles it.
_MORE_THAN_SEARCH_RE = re.compile(
    r"\b(?:and|then|aur|or|phir|fir)\b.*\b(?:send|mail|email|save|write|open|create|type|play|bhej\w*|likh\w*|khol\w*|bana\w*)\b",
    re.IGNORECASE,
)


def match_deep_search(query: str) -> str | None:
    """The topic, when the whole request is 'research this'."""
    text = " ".join((query or "").split())
    hit = _DEEP_SEARCH_HI_RE.match(text) or _DEEP_SEARCH_EN_RE.match(text)
    if not hit or _MORE_THAN_SEARCH_RE.search(text):
        return None
    return hit.group("query").strip() or None


_OPEN_URL_RE = re.compile(
    r"^(?:please\s+)?(?:open|go\s+to|visit|launch)\s+(?P<url>https?://[^\s]+|[a-zA-Z0-9.-]+\.(?:com|org|net|io|ai|dev|app|in)(?:/[^\s]*)?)[.!?]*$",
    re.IGNORECASE,
)
_BROWSER_PROCESS_NAMES = frozenset(
    {
        "chrome",
        "msedge",
        "edge",
        "firefox",
        "brave",
        "opera",
        "vivaldi",
        "arc",
        "thorium",
        "comet",
        "librewolf",
        "waterfox",
        "zen",
    }
)
_SCROLL_RE = re.compile(
    r"^(?:please\s+)?scroll\s+(?P<dir>up|down)(?:\s+(?:by\s+)?(?P<num>\d{1,2}|a|one|two|three|half)(?:\s+(?:full\s+)?(?P<unit>pages?|notches|lines))?)?[.!?]*$"
    r"|^(?:page\s+(?P<pdir>up|down)|(?P<hdir>neeche|niche|upar)\s+scroll\s+karo)[.!?]*$",
    re.IGNORECASE,
)
_REPEAT_SCROLL_RE = re.compile(
    r"^(?:again|once\s+more|one\s+more(?:\s+page)?|another\s+page|keep\s+scrolling|scroll\s+more|(?:a\s+)?little\s+more|thoda\s+aur(?:\s+(?:neeche|niche|upar))?|aur\s+(?:neeche|niche|upar))[.!?]*$",
    re.IGNORECASE,
)
_SHORTCUT_PATTERNS: dict[str, re.Pattern[str]] = {
    "new_tab": re.compile(r"^(?:open\s+)?(?:a\s+)?new\s+tab[.!?]*$", re.IGNORECASE),
    "next_tab": re.compile(r"^(?:go\s+to\s+|switch\s+to\s+)?(?:the\s+)?next\s+tab[.!?]*$", re.IGNORECASE),
    "prev_tab": re.compile(r"^(?:go\s+to\s+|switch\s+to\s+)?(?:the\s+)?(?:previous|prev)\s+tab[.!?]*$", re.IGNORECASE),
    "reload": re.compile(r"^(?:reload|refresh)(?:\s+(?:the|this)\s+page)?[.!?]*$", re.IGNORECASE),
    "back": re.compile(r"^(?:go\s+)?back(?:\s+a\s+page)?[.!?]*$", re.IGNORECASE),
    "forward": re.compile(r"^go\s+forward[.!?]*$", re.IGNORECASE),
    "find": re.compile(r"^(?:find\s+(?:on|in)\s+(?:this|the)\s+page|(?:open|show)\s+(?:the\s+)?find\s+bar)[.!?]*$", re.IGNORECASE),
    "zoom_in": re.compile(r"^zoom\s+in[.!?]*$", re.IGNORECASE),
    "zoom_out": re.compile(r"^zoom\s+out[.!?]*$", re.IGNORECASE),
    "undo": re.compile(r"^undo(?:\s+(?:that|it|this))?[.!?]*$", re.IGNORECASE),
}
# One-step Hinglish commands, rewritten to the English form the patterns above already understand.
_HI_TAIL = r"(?:\s+(?:do|dena|dijiye|de|na|please|yaar))*[.!?]*$"
_HI_DO = r"(?:k(?:a)?r(?:o|na|iye)?|kro)"
_HINGLISH_REWRITES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern + _HI_TAIL, re.IGNORECASE), english)
    for pattern, english in (
        (rf"^(?:awa+z|volume|sound)\s+(?:ko\s+)?(?P<n>\d{{1,3}})\s*(?:%|percent|pratishat)?\s*(?:par\s+|pe\s+|pr\s+)?{_HI_DO}", r"set volume to \g<n>"),
        (rf"^(?:awa+z|volume|sound)\s+(?:ko\s+)?(?:thoda\s+|thodi\s+)?(?:badha+o?|bada+o?|tez\s+{_HI_DO}|zya+da\s+{_HI_DO})", "volume up"),
        (rf"^(?:awa+z|volume|sound)\s+(?:ko\s+)?(?:thoda\s+|thodi\s+)?(?:ghata+o?|kam\s+{_HI_DO}|dheemi\s+{_HI_DO})", "volume down"),
        (rf"^(?:awa+z|volume|sound)\s+(?:ko\s+)?(?:band|mute)\s+{_HI_DO}", "mute"),
        (rf"^(?:page\s+)?(?:ko\s+)?(?:thoda\s+)?(?:neeche|niche)\s+(?:scroll\s+)?{_HI_DO}", "scroll down"),
        (rf"^(?:page\s+)?(?:ko\s+)?(?:thoda\s+)?(?:u+par)\s+(?:scroll\s+)?{_HI_DO}", "scroll up"),
        (rf"^screenshot\s+(?:le(?:lo)?|lo|{_HI_DO})", "take a screenshot"),
        (r"^battery\s+(?:kitni|kitna)(?:\s+(?:hai|h|bachi|bacha))*", "battery status"),
        (rf"^(?P<app>[a-zA-Z0-9._+\-]+(?:\s+[a-zA-Z0-9._+\-]+)?)\s*,?\s+(?:ko\s+)?(?:khol(?:o|na|iye)?|open\s+{_HI_DO}|chalu\s+{_HI_DO})", r"open \g<app>"),
        # "Notepad, open." - the name first, as speech often arrives.
        (r"^(?!(?:is|are|it|the|what|which|why|how|kya)\b)(?P<app>[a-zA-Z0-9+\-]+(?:\s+[a-zA-Z0-9+\-]+)?)\s*,\s*(?:open|khol(?:o|na)?)", r"open \g<app>"),
        (rf"^(?P<app>[a-zA-Z0-9._+\-]+(?:\s+[a-zA-Z0-9._+\-]+)?)\s+(?:ko\s+)?(?:band|close)\s+{_HI_DO}", r"close \g<app>"),
    )
)


# "YouTube pe chamma chamma gaana chalao", as speech-to-text writes it in either script.
_HINGLISH_REWRITES = (
    *_HINGLISH_REWRITES,
    (
        re.compile(
            r"^(?:youtube|you tube|यूट्यूब|यूटूब|युटुब)\s+(?:pe|par|per|पे|पर)\s+(?:r\s+)?(?P<q>.{2,70}?)\s+"
            r"(?:(?:gaana|gana|song|video|गाना|सॉन्ग|वीडियो)\s+)?"
            r"(?:play\s+(?:karo|kar do|karu)|chala(?:o|ye|iye|yen|na| do| dena| dijiye)|chalu karo|laga(?:o|ye|iye|na| do| dena)|baja(?:o|ye|iye|na| do| dena)|"
            r"(?:प्ले|चालू)\s+(?:करो|कर दो|करू|करूँ)|चलाओ|चला दो|लगाओ|बजाओ|बजा दो)[.!?।]*$",
            re.IGNORECASE,
        ),
        r"play \g<q> on youtube",
    ),
)


# Something to do on the screen, not to chat about: "is channel ko subscribe karo", "click the blue button".
_SCREEN_ACTION_RE = re.compile(
    r"^(?:please\s+)?(?:subscribe|unsubscribe|like|follow|unfollow|click|press|tap)\b"
    r"|\b(?:subscribe|unsubscribe|like|follow|unfollow|click|press|tap)\s+(?:kar\b|karo|kardo|kar do|karna)"
    r"|(?:सब्सक्राइब|लाइक|फॉलो|क्लिक)\s*(?:करो|कर दो|करें)",
    re.IGNORECASE,
)

# Lines speech-to-text invents from silence or a video playing nearby; nobody said them as a command.
_STT_INVENTED_RE = re.compile(
    r"^\W*(?:(?:please\s+)?(?:like\s+and\s+)?subscribe\s+to\s+(?:our|my|the)(?:\s+youtube)?\s+channel(?:\s+for\s+more\s+videos?(?:\s+like\s+this)?)?"
    r"|(?:thanks|thank you)(?:\s+so\s+much)?\s+for\s+watching(?:\s+(?:this|the)\s+video)?"
    r"|don'?t\s+forget\s+to\s+(?:like\s+and\s+)?subscribe)\W*$",
    re.IGNORECASE,
)


# Subscribe only, nothing else in the sentence; the channel is the one on screen unless a name was said.
_YT_SUBSCRIBE_RES = (
    re.compile(
        r"^(?:please\s+)?subscribe(?:\s+to)?(?:\s+(?:this|the|my\s+open))?(?:\s+(?P<name>(?!and\b|then\b|kar|कर).{2,40}?))??(?:\s+(?:youtube\s+)?channel)?[.!]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:(?:is|iss|ye|yeh|this|मेरे|इस)\s+)?(?:(?P<name>(?!youtube\b|you tube\b|channel\b|यूट्यूब|चैनल).{2,40}?)\s+)??"
        r"(?:(?:youtube|you tube|यूट्यूब)\s+)?(?:ke\s+|wale\s+)?(?:(?:channel|चैनल)\s+)?(?:ko\s+|को\s+)?"
        r"(?:subscribe|सब्सक्राइब)\s+(?:karo|kar\s*do|kardo|kar\s+dena|kijiye|करो|कर\s+दो)[.!।]*$",
        re.IGNORECASE,
    ),
)


def match_subscribe(text: str) -> dict[str, str] | None:
    clean = " ".join((text or "").split())
    if re.search(r"\b(?:and|then|aur|phir|fir|not|mat|unsubscribe|kaise|kaisa|kya|kyu|kyun|kyon|kab|how|why|what)\b|और|मत|कैसे|क्या|\?", clean, re.IGNORECASE):
        return None
    for pattern in _YT_SUBSCRIBE_RES:
        hit = pattern.match(clean)
        if hit:
            name = (hit.group("name") or "").strip()
            return {"channel": name} if name.lower() not in {"", "is", "this", "to", "it", "isko", "ise"} else {}
    return None


# "Notepad kholo aur usme X likho": X is given word for word. A poem, a letter or a second job needs the planner.
_NOTE_RES = (
    re.compile(
        r"^(?:notepad|नोटपैड)\s+(?:(?:kholo|khol\s*do|open\s+karo|खोलो|खोल\s+दो)\s+(?:aur|or|और|phir|fir)?\s*)?"
        r"(?:(?:usme|usmein|us\s+mein|isme|mein|me|main|par|pe|उसमें|में|पर)\s+)?(?:ye\s+|yeh\s+|यह\s+)?(?P<text>.+?)\s+"
        r"(?:likho|likh\s*do|type\s+karo|type\s+kar\s*do|लिखो|लिख\s+दो)[.!।]*$", re.IGNORECASE),
    re.compile(r"^(?:please\s+)?open\s+notepad\s+(?:and|then|and\s+then)\s+(?:write|type)\s+(?:in\s+it\s+)?(?P<text>.+?)$", re.IGNORECASE),
    re.compile(r"^(?:please\s+)?(?:write|type)\s+(?P<text>.+?)\s+in\s+(?:a\s+)?notepad[.!]*$", re.IGNORECASE),
)
_NOTE_NOT_LITERAL = re.compile(
    r"\b(?:poem|poetry|kavita|shayari|story|kahani|essay|nibandh|letter|email|mail|application|summary|report|list|code|script|joke|"
    r"about|par\s+ek|ke\s+baare|details?|system|save|send|bhej\w*|karo|kardo|kholo|likh\w*|close|open|mat|not|then|phir)\b"
    r"|कविता|कहानी|निबंध|पत्र|बारे|भेज|करो|खोलो|मत|लिख", re.IGNORECASE)


def match_note(text: str) -> str | None:
    clean = " ".join((text or "").split())
    for pattern in _NOTE_RES:
        hit = pattern.match(clean)
        if hit:
            note = hit.group("text").strip().strip("\"'“”").strip()
            return note if note and not _NOTE_NOT_LITERAL.search(note) else None
    return None


_MEDIA_THING = r"(?:gaana|gana|gaane|song|music|video|media|playback|गाना|गाने|म्यूजिक|वीडियो)"
_MEDIA_RES = {
    "pause": re.compile(
        rf"^(?:please\s+)?(?:(?:pause|stop)\s+(?:the\s+|this\s+)?{_MEDIA_THING}|{_MEDIA_THING}\s+(?:ko\s+|को\s+)?"
        r"(?:(?:pause|stop|band|bandh|बंद)\s+(?:karo|kar\s*do|kardo|करो|कर\s+दो)|roko|rok\s*do|रोको|रोक\s+दो))[.!।]*$", re.IGNORECASE),
    "play": re.compile(
        rf"^(?:please\s+)?(?:resume\s+(?:the\s+|this\s+)?{_MEDIA_THING}|{_MEDIA_THING}\s+(?:ko\s+|को\s+)?"
        r"(?:(?:wapas|vapas|phir\s+se|fir\s+se|dobara|वापस|फिर\s+से)\s+(?:chalao|chala\s*do|चलाओ|चला\s+दो)|resume\s+(?:karo|kar\s*do)))[.!।]*$",
        re.IGNORECASE),
    "next": re.compile(
        rf"^(?:(?:play\s+)?(?:the\s+)?next\s+{_MEDIA_THING}|(?:agla|अगला)\s+{_MEDIA_THING}(?:\s+(?:chalao|lagao|चलाओ|लगाओ))?)[.!।]*$",
        re.IGNORECASE),
}


def match_media(text: str) -> str | None:
    """"gaana roko" -> "pause": what is already playing, through Windows' media controls."""
    clean = " ".join((text or "").split())
    return next((action for action, pattern in _MEDIA_RES.items() if pattern.match(clean)), None)


# "Shorts par click karo", "click Shorts in YouTube": the name is already there, no model has to work it out.
_CLICK_RES = (
    re.compile(
        r"^(?:(?P<where>.{2,40}?)\s+(?:mein|me|main|ke|ki|ka|में|के|की)\s+)?(?P<name>.{2,40}?)\s+"
        r"(?:(?:wale\s+)?(?:button|tab|link|option|icon|बटन|टैब|लिंक)\s+)?(?:par|pe|per|ko|पर|को)\s+"
        r"(?:click|press|tap|क्लिक)\s+(?:karo|kar\s*do|kardo|kijiye|करो|कर\s+दो)[.!।]*$",
        re.IGNORECASE,
    ),
    re.compile(
        r"^(?:please\s+)?(?:click|press|tap)(?:\s+on)?(?:\s+the)?\s+(?P<name>.{2,40}?)(?:\s+(?:button|tab|link|option|icon))?"
        r"(?:\s+(?:in|on|of)\s+(?P<where>.{2,50}?))?[.!]*$",
        re.IGNORECASE,
    ),
)
_WHERE_FILLER = re.compile(
    r"\b(?:is|iss|this|the|my|open|wale|page|channel|window|app|website|site|screen|sidebar|menu)\b|इस|पेज|चैनल", re.IGNORECASE
)


def match_click(text: str) -> dict[str, str] | None:
    """{"name": ..., "where": ...} for a single named click; None when it needs thinking."""
    clean = " ".join((text or "").split())
    if re.search(r"\b(?:and|then|aur|phir|fir|not|mat|first|second|last|pehle|doosre|blue|red|green)\b|और|फिर|मत|\d|\?", clean, re.I):
        return None
    for pattern in _CLICK_RES:
        hit = pattern.match(clean)
        if hit:
            name = hit.group("name").strip(" '\"")
            where = " ".join(_WHERE_FILLER.sub(" ", hit.group("where") or "").split())
            if re.fullmatch(r"(?:is|iss|this|that|it|us|isi|yahan|here|button|link|tab)", name, re.I):
                return None
            return {"name": name, "where": where}
    return None


# An order to operate the PC, used only when the intent model gave no usable answer.
# 23 Dec: "Neera Pande ko message bhejo", "Increase the system volume by 70%" and "Stop the song" were missed and
# went to the question-answer path, which once even replied "Sending message now" with nothing sent.
_PC_ORDER_RE = re.compile(
    r"^(?:please\s+|ok\s+|ab\s+)?(?:open|launch|start|close|play|pause|stop|resume|type|search|send|message|reply|"
    r"increase|decrease|raise|lower|mute|unmute|turn\s+(?:on|off|up|down)|set\s+(?:the\s+)?volume)\b"
    r"|\b(?:khol(?:o|na|iye)?|chalao|chala\s+do|lagao|bajao|likho|likh\s+do|band\s+k(?:a)?r(?:o|do|iye)|"
    r"bhej(?:o|na|do|\s+do|iye)|badha(?:o|\s+do)|kam\s+k(?:a)?r(?:o|do)|rok(?:o|\s+do)|"
    r"(?:open|close|play|pause|stop|search|type|send|mute|unmute)\s+k(?:a)?ro)\b"
    r"|(?:खोलो|चलाओ|बजाओ|लगाओ|भेजो|भेज\s*दो|बंद\s*करो|बढ़ाओ|कम\s*करो|रोको)",
    re.IGNORECASE,
)


# Text the owner wants typed or sent ("yeh prompt likho: \"...?\"") is quoted; its "?" is not the owner asking.
_QUOTED_RE = re.compile(r'"[^"]*"|“[^”]*”|\'[^\']{8,}\'')


def is_pc_order(text: str) -> bool:
    clean = (text or "").strip()
    unquoted = _QUOTED_RE.sub(" ", clean)
    return "?" not in unquoted and bool(_PC_ORDER_RE.search(unquoted) or is_screen_action(unquoted))


def is_screen_action(text: str) -> bool:
    return bool(_SCREEN_ACTION_RE.search((text or "").strip()))


def is_invented_transcript(text: str) -> bool:
    return bool(_STT_INVENTED_RE.match((text or "").strip()))


def hinglish_to_command(text: str) -> str | None:
    """English form of a simple one-step Hinglish command, or None."""
    for pattern, english in _HINGLISH_REWRITES:
        m = pattern.match(text)
        if m:
            return m.expand(english)
    return None


_BROWSER_ONLY_SHORTCUTS = frozenset({"new_tab", "next_tab", "prev_tab", "reload", "back", "forward", "find"})


def is_browser_app(app_or_title: str | None) -> bool:
    """True when active process or window title belongs to a web browser."""
    raw = (app_or_title or "").strip().lower()
    if raw.endswith(".exe"):
        raw = raw[:-4]
    if not raw:
        return False
    return any(b in raw for b in _BROWSER_PROCESS_NAMES)
_YT_PLAY_RE = re.compile(
    r"^(?:please\s+)?play\s+(?P<query>.{2,80}?)(?:\s+on\s+youtube|\s+video)[.!?]*$",
    re.IGNORECASE,
)
# Websites with no desktop program. Apps that have both (WhatsApp, ChatGPT...) open as apps and fall back
# to their website on the desktop (policy.WEB_VERSIONS).
_SITE_SHORTCUTS: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "linkedin": "https://www.linkedin.com",
    "google": "https://www.google.com",
}
_GUIDE_UI_RE = re.compile(
    r"^(?:please\s+)?(?:highlight|point\s+to|locate|show\s+me\s+where)\s+(?:the\s+)?(?P<target>.{2,70}?)(?:\s+is)?[.!?]*$"
    r"|^(?:where\s+is\s+(?:the\s+)?)(?P<target2>.{2,60}?)(?:\s+(?:button|icon|menu|tab|option|switch|toggle|setting))[?!.]*$",
    re.IGNORECASE,
)
_COMPOUND_SPLIT_RE = re.compile(r"\s+(?:and\s+then|then|and|&)\s+|;\s*", re.IGNORECASE)
_APP_ALIASES: dict[str, str] = {
    "browser": "msedge",
    "chrome": "chrome",
    "edge": "msedge",
    "terminal": "wt",
    "powershell": "powershell",
    "cmd": "cmd",
    "explorer": "explorer",
    "file explorer": "explorer",
    "task manager": "taskmgr",
    "vs code": "code",
    "vscode": "code",
    "calculator": "calc",
    "notepad": "notepad",
}

_ULTRON_TAB_MAP: dict[str, tuple[str, str]] = {
    "home": ("/", "Home"),
    "dashboard": ("/", "Home"),
    "chat": ("/chat", "Chat"),
    "voice": ("/console", "Voice & Tasks"),
    "voice & tasks": ("/console", "Voice & Tasks"),
    "voice console": ("/console", "Voice & Tasks"),
    "console": ("/console", "Voice & Tasks"),
    "tasks": ("/tasks", "Tasks & Routines"),
    "routines": ("/tasks", "Tasks & Routines"),
    "tasks & routines": ("/tasks", "Tasks & Routines"),
    "tasks and routines": ("/tasks", "Tasks & Routines"),
    "devices": ("/devices", "Devices"),
    "remote": ("/remote", "Remote View"),
    "remote view": ("/remote", "Remote View"),
    "contacts": ("/contacts", "Contacts"),
    "files": ("/files", "My Files"),
    "my files": ("/files", "My Files"),
    "inbox": ("/inbox", "Inbox & Tasks"),
    "inbox & tasks": ("/inbox", "Inbox & Tasks"),
    "owner": ("/owner", "Owner Settings"),
    "owner settings": ("/owner", "Owner Settings"),
    "settings": ("/settings", "Settings"),
    "privacy": ("/settings", "Settings (Privacy & Shield)"),
    "privacy & shield": ("/settings", "Settings (Privacy & Shield)"),
}
_NAV_UI_RE = re.compile(
    r"^(?:please\s+)?(?:open|go\s+to|show|switch\s+to|navigate\s+to)\s+(?:ultron\s+)?(?:the\s+)?(?P<tab>[a-zA-Z0-9 &_-]{2,32}?)(?:\s+tab|\s+page)?[.!?]*$",
    re.IGNORECASE,
)


class FastIntentRouter:
    """
    Deterministic <10ms pattern router for unambiguous, single-step and safe compound
    OS/app/browser/guide commands. Returns None for complex, conditional, or ambiguous
    prompts so the LLM orchestrator handles them.
    """

    _LAST_SCROLL_BY_USER: dict[str, tuple[float, int]] = {}
    SCROLL_REPEAT_WINDOW_S = 15.0

    @classmethod
    def record_scroll(cls, user_id: str, delta_y: int) -> None:
        cls._LAST_SCROLL_BY_USER[str(user_id or "default")] = (time.monotonic(), int(delta_y))

    def match(
        self,
        query: str,
        *,
        active_app: str | None = None,
        user_id: str | None = None,
    ) -> FastIntentMatch | None:
        return self._match_single(query, active_app=active_app, user_id=user_id)

    def match_plan(
        self,
        query: str,
        *,
        max_steps: int = 4,
        active_app: str | None = None,
        user_id: str | None = None,
    ) -> list[FastIntentMatch] | None:
        """
        Matches either a single deterministic command or a safe sequential compound command
        (e.g. 'mute volume and open youtube and open notepad') with zero LLM calls.
        Returns None unless EVERY clause resolves deterministically.
        """
        from app.nexus.application.recipes import match_system_report_teams

        person = match_system_report_teams(query)
        if person:
            return [
                FastIntentMatch(
                    action="recipe.system_report_teams",
                    parameters={"person": person},
                    strategy="recipe",
                    title=f"System report -> Notepad -> send to {person} on Teams",
                )
            ]

        topic = match_deep_search(query)
        if topic:
            return [
                FastIntentMatch(
                    action="web.search_agent",
                    parameters={"query": topic, "depth": "deep", "max_sources": 6},
                    strategy="web",
                    title=f"Deep web search: {topic}"[:120],
                )
            ]

        single = self._match_single(query, active_app=active_app, user_id=user_id)
        if single is not None:
            return [single]

        text = (query or "").strip()
        if not text or len(text) > 220:
            return None
        # Reject explanatory/conditional words even inside compound prompts
        stripped_connectors = re.sub(r"\b(?:and\s+then|then|and)\b", " ", text, flags=re.IGNORECASE)
        if _COMPLEX_CLAUSE_RE.search(stripped_connectors):
            return None

        clauses = [c.strip() for c in _COMPOUND_SPLIT_RE.split(text) if c and c.strip()]
        if len(clauses) < 2 or len(clauses) > max_steps:
            return None

        steps: list[FastIntentMatch] = []
        for clause in clauses:
            hit = self._match_single(clause, active_app=active_app, user_id=user_id)
            if hit is None:
                return None
            steps.append(hit)
        return steps

    def _match_single(
        self,
        query: str,
        *,
        active_app: str | None = None,
        user_id: str | None = None,
    ) -> FastIntentMatch | None:
        t0 = time.perf_counter()
        text = (query or "").strip()
        if not text or len(text) > 120:
            return None
        subscribe = match_subscribe(text)
        if subscribe is not None:
            return self._hit("recipe.youtube_subscribe", subscribe, "Subscribe to the open YouTube channel", t0)
        note = match_note(text)
        if note:
            return self._hit("recipe.notepad_note", {"text": note}, "Write it in Notepad", t0)
        watch = match_watch(text)
        if watch:
            return self._hit("recipe.laptop_watch", {"mode": watch}, f"Laptop watch: {watch}", t0)
        media = match_media(text)
        if media:
            return self._hit("media.control", {"action": media}, f"Media: {media}", t0)
        text = hinglish_to_command(text) or text

        # Zero-LLM contextual instant browser shortcuts & relative scroll follow-ups (Freefall instant.py)
        uid_key = str(user_id or "default")
        if _REPEAT_SCROLL_RE.match(text):
            last = self._LAST_SCROLL_BY_USER.get(uid_key)
            if last is not None and (time.monotonic() - last[0]) <= self.SCROLL_REPEAT_WINDOW_S:
                prev_dy = last[1]
                lower_t = text.lower()
                if "little" in lower_t or "thoda" in lower_t:
                    new_dy = int(prev_dy / 2) or (-2 if prev_dy < 0 else 2)
                else:
                    new_dy = prev_dy
                if "upar" in lower_t:
                    new_dy = abs(new_dy)
                elif "neeche" in lower_t or "niche" in lower_t:
                    new_dy = -abs(new_dy)
                self.record_scroll(uid_key, new_dy)
                return self._hit("input.scroll", {"delta_x": 0, "delta_y": new_dy}, f"Repeat scroll ({new_dy})", t0)

        scr_m = _SCROLL_RE.match(text)
        if scr_m:
            raw_dir = (scr_m.group("dir") or scr_m.group("pdir") or scr_m.group("hdir") or "down").lower()
            sign = 1 if raw_dir in {"up", "upar"} else -1
            word_nums = {"a": 1, "one": 1, "two": 2, "three": 3, "half": 0.5}
            raw_num = (scr_m.group("num") or "").lower()
            unit = (scr_m.group("unit") or "").lower()
            if scr_m.group("pdir") or unit.startswith("page"):
                count = float(word_nums.get(raw_num, raw_num or 1))
                notches = max(1, int(round(count * 8)))
            else:
                count = float(word_nums.get(raw_num, raw_num or 3))
                notches = max(1, min(30, int(round(count))))
            delta_y = sign * notches
            self.record_scroll(uid_key, delta_y)
            return self._hit("input.scroll", {"delta_x": 0, "delta_y": delta_y}, f"Scroll {raw_dir} ({abs(delta_y)})", t0)

        for sc_name, sc_rx in _SHORTCUT_PATTERNS.items():
            if sc_rx.match(text):
                if sc_name in _BROWSER_ONLY_SHORTCUTS and not is_browser_app(active_app):
                    return None  # Guard: never trigger Ctrl+T/Ctrl+R in code editors or non-browsers
                key_map = {
                    "new_tab": ("t", ["ctrl"]),
                    "next_tab": ("tab", ["ctrl"]),
                    "prev_tab": ("tab", ["ctrl", "shift"]),
                    "reload": ("r", ["ctrl"]),
                    "back": ("left", ["alt"]),
                    "forward": ("right", ["alt"]),
                    "find": ("f", ["ctrl"]),
                    "zoom_in": ("=", ["ctrl"]),
                    "zoom_out": ("-", ["ctrl"]),
                    "undo": ("z", ["ctrl"]),
                }
                k, mods = key_map[sc_name]
                return self._hit("input.key_press", {"key": k, "modifiers": mods}, f"Instant shortcut: {sc_name}", t0)

        # Reject multi-step / conditional / explanatory queries immediately
        if _COMPLEX_CLAUSE_RE.search(text) or len(text.split()) > 8:
            return None

        guide_match = _GUIDE_UI_RE.match(text)
        if guide_match:
            target = (guide_match.group("target") or guide_match.group("target2") or "").strip()
            if target:
                return self._hit("ui.guide", {"target": target}, f"Locate '{target}' on screen", t0)

        if _SCREENSHOT_RE.match(text):
            return self._hit("system.screenshot", {}, "Take screenshot", t0)

        if _LOCK_SCREEN_RE.match(text):
            return self._hit("system.lock", {}, "Lock workstation screen", t0)

        if _SYSTEM_STATUS_RE.match(text):
            return self._hit("system.battery", {}, "Check system/battery status", t0)

        if _VOLUME_UP_RE.match(text):
            return self._hit("system.volume", {"action": "up"}, "Increase volume", t0)

        if _VOLUME_DOWN_RE.match(text):
            return self._hit("system.volume", {"action": "down"}, "Decrease volume", t0)

        if _VOLUME_MUTE_RE.match(text):
            is_unmute = text.lower().startswith("unmute")
            return self._hit(
                "system.volume",
                {"action": "unmute" if is_unmute else "mute"},
                "Toggle volume mute",
                t0,
            )

        vol_match = _VOLUME_SET_RE.match(text)
        if vol_match:
            level = max(0, min(100, int(vol_match.group("level"))))
            return self._hit("system.volume", {"action": "set", "level": level}, f"Set volume to {level}%", t0)

        if _CLIPBOARD_GET_RE.match(text):
            return self._hit("clipboard.get", {}, "Read clipboard", t0)

        search_match = _WEB_SEARCH_RE.match(text)
        if search_match:
            q = search_match.group("query").strip()
            if q:
                return self._hit("web.search", {"query": q}, f"Search web: {q}", t0)

        yt_match = _YT_PLAY_RE.match(text)
        if yt_match:
            q = yt_match.group("query").strip()
            if q:
                return self._hit(
                    "browser.open_url",
                    {"url": f"https://www.youtube.com/results?search_query={quote_plus(q)}", "play": True},
                    f"Play on YouTube: {q}",
                    t0,
                )

        url_match = _OPEN_URL_RE.match(text)
        if url_match:
            raw_url = url_match.group("url").strip()
            full_url = raw_url if raw_url.lower().startswith(("http://", "https://")) else f"https://{raw_url}"
            return self._hit("browser.open_url", {"url": full_url}, f"Open {raw_url}", t0)

        nav_match = _NAV_UI_RE.match(text)
        if nav_match:
            tab_key = " ".join(nav_match.group("tab").strip().lower().split())
            if tab_key in _ULTRON_TAB_MAP:
                route, label = _ULTRON_TAB_MAP[tab_key]
                return self._hit("ui.navigate", {"route": route, "label": label}, f"Open ULTRON {label}", t0)

        open_match = _OPEN_APP_RE.match(text)
        if open_match:
            app_name = open_match.group("app").strip()
            # Guard against generic non-app nouns
            if app_name.lower() in {"a", "the", "file", "document", "link", "url", "tab", "window"}:
                return None
            if app_name.lower() in _SITE_SHORTCUTS:
                return self._hit("browser.open_url", {"url": _SITE_SHORTCUTS[app_name.lower()]}, f"Open {app_name}", t0)
            resolved = _APP_ALIASES.get(app_name.lower(), app_name)
            return self._hit("app.open", {"app_name": resolved}, f"Open {app_name}", t0)

        close_match = _CLOSE_APP_RE.match(text)
        if close_match:
            app_name = close_match.group("app").strip()
            if app_name.lower() in {"a", "the", "file", "document", "tab", "window"}:
                return None
            return self._hit("app.close", {"app_name": app_name}, f"Close {app_name}", t0)

        return None

    @staticmethod
    def _hit(action: str, parameters: dict[str, Any], title: str, t0: float) -> FastIntentMatch:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return FastIntentMatch(
            action=action,
            parameters=parameters,
            strategy="fast_router",
            confidence=1.0,
            title=title,
            latency_ms=latency_ms,
        )
