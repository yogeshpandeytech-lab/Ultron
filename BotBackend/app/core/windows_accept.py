"""Keep the server listening on Windows when a client disappears while connecting.

Python's Windows event loop closes the listening socket after one failed accept (for example WinError 64 when an app
is killed mid-connect). The process stays alive but refuses every new connection. Here only that one client is skipped.
"""
from __future__ import annotations

import asyncio
import logging
import sys
from typing import Any

logger = logging.getLogger(__name__)

# The client went away: netname deleted, connection aborted by network/local side, reset by peer, semaphore timeout.
CLIENT_GONE = frozenset({64, 121, 1236, 10053, 10054})


def keep_listening_after_failed_accept() -> bool:
    """Patch the loop once. Returns True when the patch is in place."""
    if sys.platform != "win32":
        return False
    from asyncio import windows_events

    proactor = windows_events.IocpProactor
    if getattr(proactor, "_ultron_accept_patched", False):
        return True
    original = proactor.accept

    def accept(self: Any, listener: Any) -> Any:
        async def next_client() -> Any:
            while True:
                try:
                    return await original(self, listener)
                except OSError as exc:
                    if getattr(exc, "winerror", None) not in CLIENT_GONE or listener.fileno() == -1:
                        raise
                    logger.info("A client left while connecting (WinError %s); still listening", exc.winerror)

        return asyncio.ensure_future(next_client(), loop=self._loop)

    proactor.accept = accept
    proactor._ultron_accept_patched = True
    return True
