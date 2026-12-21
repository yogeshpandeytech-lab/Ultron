"""Read a spoken or typed answer to an open "Approve this step?" prompt.

Only a whole utterance that is clearly an answer counts. A bare "haan", "ok" or
a longer sentence that merely contains "approve" is not permission: the step may
send a message or delete a file. The desktop client has the same rules in
ultron-desktop-client/src/lib/voiceApproval.ts.
"""

from __future__ import annotations

import re

_NAME = r"(?:(?:hey )?(?:ultron|अल्ट्रॉन) )?"
_YES_PREFIX = r"(?:(?:haan|han|ha|yes|ok|okay|theek hai|thik hai|हाँ|हां|ठीक है) )?"
_APPROVE = r"(?:approve|approved|confirm|confirmed|manzoor|अप्रूव|अप्रूवड|कन्फर्म|कंफर्म|मंजूर|मंज़ूर)"
_DO = r"(?: (?:it|this|kar do|kardo|kar de|karo|kijiye|kar dijiye|hai|कर दो|करो|कर दे|कीजिए|है))?"
_TAIL = r"(?: (?:please|ultron|प्लीज))?"

_APPROVE_RE = re.compile(rf"^{_NAME}{_YES_PREFIX}{_APPROVE}{_DO}{_TAIL}$")
_DENY_RE = re.compile(
    rf"^{_NAME}(?:(?:no|nahi|nahin|नहीं) )?"
    r"(?:no|nahi|nahin|नहीं|cancel|cancel kar do|cancel karo|reject|reject kar do|deny|mat karo|mat bhejo|"
    r"rehne do|do not approve|dont approve|approve mat karo|कैंसल|कैंसल कर दो|रिजेक्ट|मत करो|रहने दो)"
    rf"{_TAIL}$"
)


def parse_decision(text: str) -> bool | None:
    """True = approve, False = decline, None = not an answer to the prompt."""
    cleaned = re.sub(r"[.,!?।'’\-]+", " ", (text or "").casefold().replace("don't", "dont"))
    cleaned = " ".join(cleaned.split())
    if _DENY_RE.match(cleaned):
        return False
    if _APPROVE_RE.match(cleaned):
        return True
    return None
