"""Keep Redis running. On this PC it is a Docker container, so when Docker Desktop is closed (for
example after a restart) Redis is gone too and the rate limiter and task memory stop working."""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from app.config import settings
from app.core.detached import start_detached
from app.core.redis_client import get_redis

logger = logging.getLogger(__name__)

CHECK_EVERY_S = 60.0
DOCKER_DESKTOP = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Docker" / "Docker" / "Docker Desktop.exe"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


async def is_up() -> bool:
    try:
        return bool(await asyncio.wait_for(get_redis().ping(), timeout=5.0))
    except Exception:
        return False


def _docker(*args: str, timeout: float = 20.0) -> subprocess.CompletedProcess | None:
    docker = shutil.which("docker")
    if not docker:
        return None
    try:
        return subprocess.run(
            [docker, *args], capture_output=True, text=True, timeout=timeout, creationflags=_NO_WINDOW
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def start(port: int) -> str:
    """Start the stopped container that publishes the Redis port, or Docker Desktop itself.
    Returns what was done: "container", "docker", "running" (the container already runs, Redis was
    only slow to answer, so nothing was started), or "" when nothing could be started."""
    engine = _docker("info", "--format", "{{.ServerVersion}}")
    if engine is not None and engine.returncode == 0:
        running = _docker("ps", "-q", "--filter", f"publish={port}")
        if running is not None and running.returncode == 0 and running.stdout.split():
            return "running"
        found = _docker("ps", "-a", "-q", "--filter", f"publish={port}")
        if found is None or found.returncode != 0 or not found.stdout.split():
            return ""
        container_id = found.stdout.split()[0]
        started = _docker("start", container_id)
        return "container" if started is not None and started.returncode == 0 else ""
    if DOCKER_DESKTOP.is_file():
        # The container is set to restart with Docker, so starting Docker Desktop brings Redis back.
        # Detached: Docker (and Redis with it) must keep running when the backend stops.
        start_detached([str(DOCKER_DESKTOP)])
        return "docker"
    return ""


# Snapshot to disk after 60 s with any change. The old container runs with `--save ""`, so without this
# every Redis restart wiped the live memory; Redis reloads the snapshot (dump.rdb in /data) when it starts.
SNAPSHOT_RULE = "60 1"


async def keep_snapshots_on() -> bool:
    """Make sure Redis writes its data to disk. Set again after each Redis restart, which forgets it."""
    redis = get_redis()
    current = (await redis.config_get("save")).get("save", "")
    if current.strip():
        return False
    await redis.config_set("save", SNAPSHOT_RULE)
    logger.info("Redis was not saving to disk; turned on snapshots so its data survives a restart")
    return True


async def keep_redis_running() -> None:
    """Only for a Redis on this computer; a remote Redis is somebody else's to run."""
    target = urlparse(settings.REDIS_URL)
    if target.hostname not in {"127.0.0.1", "localhost", "::1"}:
        return
    port = target.port or 6379
    docker_started_at = -1e9
    while True:
        try:
            if await is_up():
                await keep_snapshots_on()
            else:
                now = asyncio.get_running_loop().time()
                if now - docker_started_at > 300:  # Docker Desktop takes a minute or two to come up
                    done = await asyncio.to_thread(start, port)
                    if done == "docker":
                        docker_started_at = now
                        logger.info("Redis was down and Docker Desktop was closed; started Docker Desktop")
                    elif done == "container":
                        logger.info("Redis was down; started its Docker container")
                    elif done == "running":
                        logger.info("Redis did not answer in time, but its container is running; left it alone")
                    else:
                        logger.warning("Redis is down and could not be started (no container publishes port %s)", port)
        except Exception as exc:
            logger.warning("Could not start Redis: %s", type(exc).__name__)
        await asyncio.sleep(CHECK_EVERY_S)
