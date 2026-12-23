"""One prompt layout for every model, with a size limit per part and for the whole.

Small free models (Groq 8B/20B, Ollama) lose the goal when the prompt fills up with tool output, memories and
rules. So every task prompt is built the same way:

    ### GOAL            <- always first, never cut
    ### <other parts>   <- each cut to its own limit; when the whole is too big, the least important go first
    ### REMEMBER THE GOAL <- the goal again at the end, where small models look last

Plain "### NAME" headings work for every model (OpenAI, Groq, Gemini, Ollama, Claude) without any special syntax.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime

# Rough size the whole user prompt may reach. About 4 characters per token, so ~3,000 tokens: leaves room for the
# tool list in the system prompt and the reply even on 8k-context models.
DEFAULT_TOTAL_CHARS = 12_000
# A ReAct step also sends the tool catalog (~7,600 chars) and the rules (~3,500). Groq's free tier allows
# 7,000 input tokens a minute per model: an 8,600-char step prompt went over it (22 Dec, WhatsApp task) and
# every model then failed. Low-priority parts (memory, app notes, web help) are shrunk first.
REACT_STEP_CHARS = 7_000
_CUT_MARK = " ...[cut to keep the prompt short]"


@dataclass
class Part:
    name: str
    text: str
    max_chars: int
    priority: int  # higher = kept longer when the whole prompt is too big


def _cut(text: str, limit: int) -> str:
    text = text.strip()
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - len(_CUT_MARK))].rstrip() + _CUT_MARK


def build(goal: str, parts: list[Part], total_chars: int = DEFAULT_TOTAL_CHARS) -> str:
    """Goal first and last; each part within its limit; drop low-priority parts if the total is still too big."""
    goal = goal.strip()
    kept = [Part(p.name, _cut(p.text, p.max_chars), p.max_chars, p.priority) for p in parts if p.text and p.text.strip()]

    def size(items: list[Part]) -> int:
        return len(goal) * 2 + sum(len(p.text) + len(p.name) + 6 for p in items)

    # Shrink the least important parts first: halve them, then drop them.
    for part in sorted(kept, key=lambda p: p.priority):
        if size(kept) <= total_chars:
            break
        part.text = _cut(part.text, len(part.text) // 2)
        if size(kept) > total_chars:
            part.text = ""
    kept = [p for p in kept if p.text]

    sections = [f"### GOAL\n{goal}"]
    sections += [f"### {p.name}\n{p.text}" for p in kept]
    sections.append(f"### REMEMBER THE GOAL\n{goal}")
    return "\n\n".join(sections) + "\n"


def date_and_home_line() -> str:
    """Today's date and the owner's home folder. Every planner needs it: without it models searched "news 2024",
    wrote "Date: 2024-05-21" and saved files to a guessed C:\\Users\\YourUsername."""
    now = datetime.now()
    home = os.path.expanduser("~")
    return (
        f"- Today: {now.strftime('%A, %d %B %Y')}, local time {now.strftime('%H:%M')}. Use this year for "
        "anything about \"today\" or \"latest\".\n"
        f"- Owner's home folder: {home} (Documents: {os.path.join(home, 'Documents')}). Never guess another user name.\n"
    )
