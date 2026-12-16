"""
Deterministic Date Parser for Personal Contacts & Reminders.

Supports:
- Named months: "14 March", "March 14", "14th March", "14 mar", "25 Dec"
- Hinglish/Hindi month spellings: "14 march", "25 farvari", "10 august"
- Relative words: "aaj", "today", "kal", "tomorrow", "parso", "day after tomorrow", "yesterday"
- Numeric dates: "14/3", "14-3", "14/03", "14-03", "14/03/1990", "1990-03-14"
- Ambiguity detection: "03/04" or "3/4" (could be 3 April or 4 March) flags is_ambiguous=True
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
import re
from typing import Optional

MONTH_MAP = {
    # English
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
    # Hinglish phonetic variants
    "janvari": 1, "janwari": 1,
    "farvari": 2, "februari": 2,
    "mai": 5,
    "sitambar": 9, "sitamber": 9,
    "aktubar": 10, "aktuber": 10,
    "navambar": 11, "navamber": 11,
    "disambar": 12, "disamber": 12,
}

MONTH_NAMES_RE = "|".join(sorted(MONTH_MAP.keys(), key=len, reverse=True))


@dataclass
class ParsedDateResult:
    date_value: Optional[date] = None
    display_str: str = ""
    is_ambiguous: bool = False
    ambiguity_options: list[str] = field(default_factory=list)
    raw_match: str = ""


def format_date_display(d: date) -> str:
    month_names = [
        "", "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December"
    ]
    return f"{d.day} {month_names[d.month]}"


def parse_date_string(text: str, reference_date: Optional[date] = None) -> Optional[ParsedDateResult]:
    """
    Parses a date from free text.
    Returns ParsedDateResult if a date pattern is found, else None.
    """
    today = reference_date or date.today()
    lower = text.lower().strip()

    # 1. Relative dates
    rel_patterns = [
        (r"\b(kal|tomorrow)\b", today + timedelta(days=1), "Kal (Tomorrow)"),
        (r"\b(parso|parson|day after tomorrow)\b", today + timedelta(days=2), "Parso"),
        (r"\b(aaj|today)\b", today, "Aaj (Today)"),
        (r"\b(yesterday|beeta kal)\b", today - timedelta(days=1), "Yesterday"),
    ]
    for pattern, dt, label in rel_patterns:
        match = re.search(pattern, lower)
        if match:
            return ParsedDateResult(
                date_value=dt,
                display_str=f"{format_date_display(dt)} ({label})",
                raw_match=match.group(0),
            )

    # 2. Named month format: e.g. "14 March", "14th March", "14 March 1995"
    named_pattern_1 = rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({MONTH_NAMES_RE})(?:\s+(\d{{4}}))?\b"
    m1 = re.search(named_pattern_1, lower)
    if m1:
        day = int(m1.group(1))
        month_str = m1.group(2)
        month = MONTH_MAP[month_str]
        year = int(m1.group(3)) if m1.group(3) else today.year
        try:
            val = date(year, month, day)
            return ParsedDateResult(
                date_value=val,
                display_str=format_date_display(val) + (f" {year}" if m1.group(3) else ""),
                raw_match=m1.group(0),
            )
        except ValueError:
            pass

    # 3. Month first named format: e.g. "March 14", "March 14th", "March 14, 1995"
    named_pattern_2 = rf"\b({MONTH_NAMES_RE})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?\b"
    m2 = re.search(named_pattern_2, lower)
    if m2:
        month_str = m2.group(1)
        month = MONTH_MAP[month_str]
        day = int(m2.group(2))
        year = int(m2.group(3)) if m2.group(3) else today.year
        try:
            val = date(year, month, day)
            return ParsedDateResult(
                date_value=val,
                display_str=format_date_display(val) + (f" {year}" if m2.group(3) else ""),
                raw_match=m2.group(0),
            )
        except ValueError:
            pass

    # 4. Numeric formats: "14/3", "14-03", "14/03/1995", "1995-03-14"
    iso_match = re.search(r"\b(\d{4})[/-](\d{1,2})[/-](\d{1,2})\b", lower)
    if iso_match:
        year = int(iso_match.group(1))
        month = int(iso_match.group(2))
        day = int(iso_match.group(3))
        try:
            val = date(year, month, day)
            return ParsedDateResult(
                date_value=val,
                display_str=f"{format_date_display(val)} {year}",
                raw_match=iso_match.group(0),
            )
        except ValueError:
            pass

    numeric_match = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", lower)
    if numeric_match:
        n1 = int(numeric_match.group(1))
        n2 = int(numeric_match.group(2))
        year_str = numeric_match.group(3)
        year = int(year_str) if year_str else today.year
        if year < 100:
            year += 2000

        # Check ambiguity: if both n1 <= 12 and n2 <= 12 and n1 != n2
        if 1 <= n1 <= 12 and 1 <= n2 <= 12 and n1 != n2:
            try:
                opt1 = date(year, n2, n1)  # DD/MM (Standard Indian/British)
                opt2 = date(year, n1, n2)  # MM/DD (US)
                return ParsedDateResult(
                    date_value=opt1,
                    display_str=format_date_display(opt1),
                    is_ambiguous=True,
                    ambiguity_options=[format_date_display(opt1), format_date_display(opt2)],
                    raw_match=numeric_match.group(0),
                )
            except ValueError:
                pass

        # If n1 > 12: must be DD/MM
        if n1 > 12 and 1 <= n2 <= 12:
            try:
                val = date(year, n2, n1)
                return ParsedDateResult(
                    date_value=val,
                    display_str=format_date_display(val),
                    raw_match=numeric_match.group(0),
                )
            except ValueError:
                pass

        # If n2 > 12 and n1 <= 12: must be MM/DD
        if n2 > 12 and 1 <= n1 <= 12:
            try:
                val = date(year, n1, n2)
                return ParsedDateResult(
                    date_value=val,
                    display_str=format_date_display(val),
                    raw_match=numeric_match.group(0),
                )
            except ValueError:
                pass

        # If n1 == n2 (e.g. 5/5)
        if 1 <= n1 <= 12 and n1 == n2:
            try:
                val = date(year, n1, n2)
                return ParsedDateResult(
                    date_value=val,
                    display_str=format_date_display(val),
                    raw_match=numeric_match.group(0),
                )
            except ValueError:
                pass

    return None
