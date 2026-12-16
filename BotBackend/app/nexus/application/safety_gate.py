"""Hardened GUI Safety Gate & Prompt-Injection Homoglyph Shield.

Reverse-engineered from Freefall's `safety/gate.py` & `decide/local.py`:
- Strips zero-width / invisible Unicode format marks (`_INVISIBLE`)
- Maps Cyrillic & Greek visual lookalikes (`_LOOKALIKES`, e.g. 'Ѕеnd' -> 'Send')
- Escalates irreversible GUI actions (Send, Delete, Pay, Sign In, Checkout, etc.
  across English + Hindi + major languages) to operator confirmation while
  allowing harmless dialog cancel/close buttons (`BACKS_OUT`)
- Blocks sneaky shell-pipe downloads (`curl ... | sh`, `curl ... | pwsh`, etc.)
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

Verdict = Literal["allow", "confirm", "deny"]

_INVISIBLE_RE = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e"
    "\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0]"
)

_LOOKALIKES = str.maketrans(
    {
        "а": "a", "в": "b", "е": "e", "ё": "e", "з": "3", "і": "i", "ї": "i",
        "ј": "j", "к": "k", "м": "m", "н": "h", "о": "o", "р": "p", "с": "c",
        "т": "t", "у": "y", "х": "x", "ѕ": "s", "ԁ": "d", "ԛ": "q", "ԝ": "w",
        "һ": "h", "ӏ": "l", "α": "a", "β": "b", "ε": "e", "η": "n", "ι": "i",
        "κ": "k", "μ": "m", "ν": "v", "ο": "o", "ρ": "p", "τ": "t", "υ": "u",
        "χ": "x", "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    }
)

RISKY_RE = re.compile(
    r"\b(send(?:s|ing)?|sent|submit(?:s|ting)?|submissions?|repl(?:y|ies|ying)|forward(?:s|ing)?|"
    r"publish(?:es|ing)?|post(?:s|ing)?|tweet(?:s|ing)?|delet(?:e|es|ing|ions?)|remov(?:e|es|ing|al)|"
    r"eras(?:e|es|ing|ure)|trash(?:es|ing)?|empty(?:ing)?\s+(?:the\s+)?trash|permanently|"
    r"uninstall(?:s|ing)?|format|rm\s+-rf|drop\s+table|buy(?:s|ing)?|purchas(?:e|es|ing)|pay(?:s|ing)?|"
    r"payments?|checkout|plac(?:e|es|ing)\s+(?:an?\s+|the\s+|your\s+)?orders?|order\s+now|transfer(?:s|ring)?|"
    r"wires?|passwords?|passcodes?|passphrases?|credentials?|(?:api|secret|private)\s+keys?|"
    r"unsubscrib(?:e|es|ing)|sign(?:s|ing)?[\s-]*in|log(?:s|ging)?[\s-]*in|logins?|resend(?:s|ing)?|"
    r"cancel(?:s|ing|ling)?\s+(?:my\s+|the\s+|your\s+)?(?:subscriptions?|membership|plan|account|order))\b",
    re.I,
)

RISKY_HINDI_RE = re.compile("भेज|हटा|मिटा|डिलीट|खरीद|भुगतान|सबमिट|पासवर्ड|लॉगिन|साइन इन")

BACKS_OUT_RE = re.compile(
    r"^(?:cancel|no|not\s+now|don['’]?t\b.*|keep\b.*|close|back|dismiss|never\s+mind|नहीं|रद्द(?:\s+करें)?|बंद\s+करें)$",
    re.I,
)

_PIPE_TO_SHELL_RE = re.compile(
    r"\b(?:curl|wget)\b[^\r\n|]*\|\s*(?:(?:env|nohup|xargs|sudo)\b[^\r\n|]*\s)?"
    r"(?:(?:ba|z|da|k|a|c|tc|mk|ya)?sh|fish|pwsh(?:\.exe)?|powershell(?:\.exe)?|python[0-9.]*|osascript)\b",
    re.I,
)

_SUB_TO_SHELL_RE = re.compile(
    r"\b(?:sh|bash|zsh|pwsh|powershell(?:\.exe)?|iex|invoke-expression)\b[^\r\n]*(?:\$\(|`|<\()\s*(?:[^\r\n]*(?:curl|wget|iwr|invoke-webrequest))\b",
    re.I,
)


def normalize_for_safety(text: str) -> tuple[str, str]:
    """Return (stripped_nfkc_text, homoglyph_folded_ascii_copy) without dropping script info."""
    stripped = _INVISIBLE_RE.sub("", text or "")
    nfkc = unicodedata.normalize("NFKC", stripped)
    folded = nfkc.lower().translate(_LOOKALIKES)
    return nfkc, folded


def is_risky_target_label(label: str | None) -> bool:
    """True when an element label/target contains a risky irreversible keyword (even spoofed via homoglyphs)."""
    if not label or not label.strip():
        return False
    nfkc, folded = normalize_for_safety(label)
    if BACKS_OUT_RE.match(nfkc.strip()) or BACKS_OUT_RE.match(folded.strip()):
        return False
    return bool(RISKY_RE.search(nfkc) or RISKY_RE.search(folded) or RISKY_HINDI_RE.search(nfkc))


def contains_shell_injection(text: str | None) -> bool:
    """Detect obfuscated remote-fetch-to-shell pipes (e.g. 'curl x | sh' or 'iex $(iwr ...)')."""
    if not text:
        return False
    nfkc, folded = normalize_for_safety(text)
    joined_nfkc = nfkc.replace("\\\n", " ").replace("`\n", " ")
    joined_folded = folded.replace("\\\n", " ").replace("`\n", " ")
    return bool(
        _PIPE_TO_SHELL_RE.search(joined_nfkc)
        or _PIPE_TO_SHELL_RE.search(joined_folded)
        or _SUB_TO_SHELL_RE.search(joined_nfkc)
        or _SUB_TO_SHELL_RE.search(joined_folded)
    )


@dataclass(frozen=True)
class GateResult:
    verdict: Verdict
    reason: str
    normalized_text: str


def evaluate_action_safety(
    *,
    action_name: str,
    target_label: str | None = None,
    typed_text: str | None = None,
    command_text: str | None = None,
    is_password: bool = False,
    in_dialog: bool = False,
) -> GateResult:
    """Deterministic safety gate for desktop actions (click, UIA, type, shell)."""
    for candidate in (command_text, typed_text):
        if candidate and contains_shell_injection(candidate):
            return GateResult(
                verdict="deny",
                reason="Blocked unsafe remote-fetch shell execution pattern",
                normalized_text=normalize_for_safety(candidate)[1][:120],
            )

    if is_password:
        return GateResult(
            verdict="confirm",
            reason="Target element is a password or credential field — operator confirmation required",
            normalized_text="",
        )

    if target_label and is_risky_target_label(target_label):
        return GateResult(
            verdict="confirm",
            reason=f"Irreversible or high-risk target '{target_label.strip()[:60]}' requires confirmation",
            normalized_text=normalize_for_safety(target_label)[1][:120],
        )

    if typed_text and ("\n" in typed_text or "\r" in typed_text) and action_name in {"input.type_text", "background.type"}:
        # Multi-line Enter inside a compose box can submit/send unintended content
        if in_dialog:
            return GateResult(
                verdict="confirm",
                reason="Multi-line text inside a dialog can trigger immediate submission",
                normalized_text=normalize_for_safety(typed_text)[1][:120],
            )

    return GateResult(verdict="allow", reason="Safe action", normalized_text="")
