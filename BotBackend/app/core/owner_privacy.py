"""The owner's Deny-List, kept in memory so every screen tool in the backend can obey it at once."""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

_denied: tuple[str, ...] = ()


def set_denylist(items: list[Any]) -> None:
    global _denied
    _denied = tuple(dict.fromkeys(str(x).strip().lower() for x in items if str(x).strip()))


def is_denied(title: str, process_name: str) -> bool:
    """True when the owner put this app or title on the Deny-List."""
    where = f"{process_name or ''} {title or ''}".lower()
    return any(item in where for item in _denied)


async def load_denylist() -> None:
    """Read the stored list when the backend starts."""
    from sqlalchemy import select

    from app.db.session import SessionMaker
    from app.db.tables import OwnerPrivacySettings

    try:
        async with SessionMaker() as session:
            rows = (await session.execute(select(OwnerPrivacySettings.denylist))).scalars().all()
        set_denylist([item for row in rows for item in json.loads(row or "[]")])
    except Exception as exc:
        logger.warning("Could not load the owner's Deny-List: %s", type(exc).__name__)
