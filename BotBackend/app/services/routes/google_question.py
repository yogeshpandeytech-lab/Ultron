"""Is a chat message asking about the owner's own Google data (mail, calendar, Drive...)?

Kept apart from chat_service so it can be used and tested without loading the whole chat stack.
"""

import re

# The owner's own Google data. Only the Google tools in the task loop can read it; a plain chat answer
# would make something up (it once claimed an "emergency stop" locked the inbox).
_GOOGLE_DATA = re.compile(
    r"\b(?:e-?mails?|e-?mail\w*|mails?|gmail|inbox|calendar|meetings?|events?|schedule|google ?(?:drive|docs?|sheets?|tasks?|contacts?)"
    r"|drive|spreadsheet)\b|ईमेल|मेल|इनबॉक्स|कैलेंडर|मीटिंग",
    re.IGNORECASE,
)
_GENERAL_HOW_TO = re.compile(r"\b(?:how (?:to|do|does)|what is|kaise \w+t[ei] h(?:ain|ai)|kya hota)\b", re.IGNORECASE)


def asks_about_google_data(query: str) -> bool:
    """"aaj ki latest email batao", "kal ki meetings", "drive mein invoice dhoondo" -> the task loop.
    "email kaise likhte hain?" stays a plain answer."""
    text = query or ""
    return bool(_GOOGLE_DATA.search(text)) and not _GENERAL_HOW_TO.search(text)
