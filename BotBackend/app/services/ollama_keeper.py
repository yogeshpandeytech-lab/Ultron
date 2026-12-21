"""Keep the local model server (Ollama) running: it is what answers when the cloud models reach their limits."""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

CHECK_EVERY_S = 60.0


async def is_up(url: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.get(f"{url.rstrip('/')}/api/version")
        return True
    except (httpx.ConnectError, httpx.ConnectTimeout):
        return False
    except httpx.HTTPError:
        return True  # busy, but there: never start a second one


def _program() -> str | None:
    own = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
    return shutil.which("ollama") or (str(own) if own.is_file() else None)


def start() -> bool:
    """Start Ollama without a window, so it cannot be closed by accident. It outlives the backend."""
    program = _program()
    if not program:
        return False
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(
        [program, "serve"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=flags,
    )
    return True


async def keep_ollama_running(url: str) -> None:
    """Start it when it is down; stop trying when it is not installed or lives on another computer."""
    if not getattr(settings, "OLLAMA_WARMUP", True) or urlparse(url).hostname not in {"127.0.0.1", "localhost", "::1"}:
        return
    while True:
        try:
            if not await is_up(url):
                if not start():
                    logger.warning("Ollama is not installed, so there is no local model to fall back to")
                    return
                logger.info("Ollama was not running; started it")
        except Exception as exc:
            logger.warning("Could not start Ollama: %s", type(exc).__name__)
        await asyncio.sleep(CHECK_EVERY_S)
