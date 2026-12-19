import re
from typing import Any

# --- Verhoeff Tables for Aadhaar ---
_VERHOEFF_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8],
    [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2],
    [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]

_VERHOEFF_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
    [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0],
    [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5],
    [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]


def _luhn_check(number_str: str) -> bool:
    digits = [int(d) for d in number_str if d.isdigit()]
    if len(digits) < 13 or len(digits) > 19:
        return False
    # Check if all digits are the same (e.g. 0000000000000000)
    if len(set(digits)) == 1:
        return False
    checksum = 0
    reverse_digits = digits[::-1]
    for i, d in enumerate(reverse_digits):
        if i % 2 == 1:
            doubled = d * 2
            checksum += doubled - 9 if doubled > 9 else doubled
        else:
            checksum += d
    return checksum % 10 == 0


def _verhoeff_check(number_str: str) -> bool:
    digits = [int(d) for d in number_str if d.isdigit()]
    if len(digits) != 12:
        return False
    if len(set(digits)) == 1:
        return False
    c = 0
    for i, d in enumerate(reversed(digits)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[i % 8][d]]
    return c == 0


# Pre-compiled Regexes
RE_PAN = re.compile(r"(?i)\b[a-z]{5}[0-9]{4}[a-z]{1}\b")
RE_API_KEYS = [
    re.compile(r"\bgsk_[a-zA-Z0-9]{32,}\b"),
    re.compile(r"\bAIza[a-zA-Z0-9_\-]{35}\b"),
    re.compile(r"\bsk-(?:live_|test_)?[a-zA-Z0-9_\-]{20,}\b"),
    re.compile(r"\bghp_[a-zA-Z0-9]{36}\b"),
]
RE_PASSWORD_PHRASE = re.compile(
    r"(?i)\b(?:mera|apna|meri|my\s+)?(?:password|pass|pwd|secret)\s*(?:is|hai|h|:|=)\s*([^\s,;'\"]+)"
)
RE_POSTAL_CONTEXT = re.compile(r"(?i)\b(?:pin\s*code|pincode|postal|zip(?:\s*code)?|address)\b")
RE_OTP_PREFIX = re.compile(
    # A bare "code is" counts only when the number follows directly: "code is BLUE-4471" is an ordinary label.
    r"(?i)(?:\bcode\s+is[\s:]{0,3}|\b(?:otp|verification\s+code|one-time\s+password|security\s+code|(?:atm|upi|login|security|secret|card)?\s*pin(?!\s*code))\b[^\d\n\r]{0,25})(\b\d{4,8}\b)"
)
RE_OTP_SUFFIX = re.compile(
    r"(?i)(\b\d{4,8}\b)(?:[^\d\n\r]{0,25}\b(?:is\s+your\s+(?:otp|verification\s+code|one-time\s+password|pin(?!\s*code))|otp|verification\s+code|pin(?!\s*code))\b)"
)
RE_AADHAAR_CANDIDATE = re.compile(r"\b\d{4}[ -]?\d{4}[ -]?\d{4}\b")
RE_CARD_CANDIDATE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")


def mask_secrets(text: str) -> tuple[str, list[dict[str, Any]]]:
    """
    Masks secrets in the input text:
    - Credit cards (Luhn valid) -> [REDACTED_CREDIT_CARD]
    - Aadhaar numbers (Verhoeff valid) -> [REDACTED_AADHAAR]
    - Indian PAN cards -> [REDACTED_PAN]
    - API keys (gsk_, AIza, sk-, ghp_) -> [REDACTED_API_KEY]
    - Passwords in phrases -> [REDACTED_PASSWORD]
    - OTPs & Auth PINs -> [REDACTED_OTP]

    OTP Rule:
    4-8 digit numbers with authentication/security context (e.g., 'OTP', 'verification code',
    'ATM pin', 'UPI pin', 'login pin', 'pin is X'). Postal codes and delivery addresses
    (e.g., 'PIN code 110001', 'pincode', 'postal address') are explicitly excluded and preserved intact.

    Returns (masked_text, spans).
    Masks only the sensitive span; preserves surrounding text.
    Never echoes secrets.
    """
    if not text:
        return text, []

    candidates: list[tuple[int, int, str]] = []

    # 1. API Keys
    for pattern in RE_API_KEYS:
        for match in pattern.finditer(text):
            candidates.append((match.start(), match.end(), "[REDACTED_API_KEY]"))

    # 2. PAN
    for match in RE_PAN.finditer(text):
        candidates.append((match.start(), match.end(), "[REDACTED_PAN]"))

    # 3. Passwords in phrases (only mask the value in group 1)
    for match in RE_PASSWORD_PHRASE.finditer(text):
        start, end = match.start(1), match.end(1)
        candidates.append((start, end, "[REDACTED_PASSWORD]"))

    # 4. OTPs & Auth PINs (Postal PIN codes and addresses are excluded)
    for match in RE_OTP_PREFIX.finditer(text):
        start, end = match.start(1), match.end(1)
        nearby = text[max(0, start - 30):min(len(text), end + 30)]
        if not RE_POSTAL_CONTEXT.search(nearby):
            candidates.append((start, end, "[REDACTED_OTP]"))
    for match in RE_OTP_SUFFIX.finditer(text):
        start, end = match.start(1), match.end(1)
        nearby = text[max(0, start - 30):min(len(text), end + 30)]
        if not RE_POSTAL_CONTEXT.search(nearby):
            candidates.append((start, end, "[REDACTED_OTP]"))

    # 5. Aadhaar (Verhoeff-valid 12-digit)
    for match in RE_AADHAAR_CANDIDATE.finditer(text):
        raw = match.group(0)
        digits = re.sub(r"\D", "", raw)
        if len(digits) == 12 and _verhoeff_check(digits):
            candidates.append((match.start(), match.end(), "[REDACTED_AADHAAR]"))

    # 6. Credit Card (Luhn-valid 13-19 digits)
    for match in RE_CARD_CANDIDATE.finditer(text):
        raw = match.group(0)
        digits = re.sub(r"\D", "", raw)
        if 13 <= len(digits) <= 19 and _luhn_check(digits):
            candidates.append((match.start(), match.end(), "[REDACTED_CREDIT_CARD]"))

    if not candidates:
        return text, []

    # Resolve overlapping spans: sort by start ascending, then length descending
    candidates.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    non_overlapping: list[tuple[int, int, str]] = []
    last_end = -1
    for start, end, label in candidates:
        if start >= last_end:
            non_overlapping.append((start, end, label))
            last_end = end

    # Construct masked string and span list
    pieces: list[str] = []
    spans: list[dict[str, Any]] = []
    curr = 0
    for start, end, label in non_overlapping:
        pieces.append(text[curr:start])
        pieces.append(label)
        spans.append({"type": label.strip("[]"), "start": start, "end": end})
        curr = end
    pieces.append(text[curr:])

    masked_text = "".join(pieces)
    return masked_text, spans


def describe_masking(spans: list[dict[str, Any]]) -> str:
    """
    Returns a human-readable summary of the masked spans without revealing secret contents.
    """
    if not spans:
        return ""
    counts: dict[str, int] = {}
    for span in spans:
        typ = span.get("type", "SECRET").replace("REDACTED_", "").lower().replace("_", " ")
        counts[typ] = counts.get(typ, 0) + 1

    parts = [f"{count} {typ}" if count == 1 else f"{count} {typ}s" for typ, count in counts.items()]
    return f"Masked sensitive items: {', '.join(parts)}."


def sanitize_email_message(subject: str, body: str) -> tuple[str, str, list[dict[str, Any]]]:
    """
    IMAP intake helper: sanitizes incoming email subject and body before storage or LLM processing.
    """
    clean_sub, spans_sub = mask_secrets(subject or "")
    clean_body, spans_body = mask_secrets(body or "")
    return clean_sub, clean_body, spans_sub + spans_body

