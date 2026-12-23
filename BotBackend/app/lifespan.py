"""Startup/shutdown: warm connections, load models, close pools.
Keep heavyweight init HERE, never at import time."""
import asyncio
import logging
import os
import sys
from contextlib import asynccontextmanager
from fastapi import FastAPI
from urllib.parse import urlparse
from app.config import settings
from app.core.qdrant_client import get_qdrant_client, close_qdrant_client
from app.providers.classifiers.emotion_detection import emotion_service
from app.core.embedding_model import get_embedder
from app.core.reranker_model import get_reranker
from app.core.owner_privacy import load_denylist
from app.core.windows_accept import keep_listening_after_failed_accept
from app.providers.classifiers.abuse_detection import get_detoxify_model

logger = logging.getLogger(__name__)

# Strong references to prevent garbage collection of background startup tasks
_background_tasks: set[asyncio.Task] = set()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: warm clients, load models into memory off the request path
    logger.info("Initializing services during application startup...")
    keep_listening_after_failed_accept()
    await load_denylist()

    # Startup security check: Enforce loopback binding unless ALLOW_LAN_BIND=true
    bind_host = None
    for i, arg in enumerate(sys.argv):
        if arg in ("--host", "-h") and i + 1 < len(sys.argv):
            bind_host = sys.argv[i + 1]
        elif arg.startswith("--host="):
            bind_host = arg.split("=", 1)[1]
    if not bind_host:
        bind_host = os.environ.get("UVICORN_HOST") or os.environ.get("HOST")

    if bind_host:
        norm_host = bind_host.strip().lower()
        if norm_host not in {"127.0.0.1", "localhost", "::1"} and not getattr(settings, "ALLOW_LAN_BIND", False):
            raise RuntimeError(
                f"FATAL: Application attempted to bind to non-loopback host '{bind_host}' while ALLOW_LAN_BIND is False. "
                f"To expose ULTRON to the local network, you must explicitly set ALLOW_LAN_BIND=true in environment or .env."
            )

    # Startup security check: Ollama must strictly bind to loopback
    ollama_url = getattr(settings, "OLLAMA_BASE_URL", None) or getattr(settings, "OLLAMA_HOST", "http://127.0.0.1:11434")
    parsed_ollama = urlparse(ollama_url)
    hostname = (parsed_ollama.hostname or "").lower()
    if hostname not in {"127.0.0.1", "localhost", "::1"}:
        logger.warning(
            "SECURITY WARNING: Ollama URL '%s' is not bound to a loopback interface! "
            "For personal Ultron, local inference must strictly bind to 127.0.0.1.",
            ollama_url,
        )

    get_qdrant_client()
    try:
        from app.services.mcp_manager import get_mcp_manager
        asyncio.create_task(get_mcp_manager().reconnect_all())
    except Exception as exc:
        logger.warning("Failed to schedule MCP auto-connect: %s", exc)
    try:
        emotion_service.load_all_models()
    except Exception:
        logger.critical("Failed to load emotion models — app cannot start", exc_info=True)
        raise

    # Sequential non-blocking warmup of Qdrant, BGE-M3, Reranker, Safety, STT, TTS & LLM engines
    is_reload_parent = "--reload" in sys.argv and os.environ.get("RUN_MAIN") != "true"
    if not is_reload_parent:
        from app.services.engine_warmup_service import get_engine_warmup_service

        warmup_task = get_engine_warmup_service().start_background_warmup()
        app.state.engine_warmup_task = warmup_task
        app.state.ollama_warmup_task = warmup_task
        _background_tasks.add(warmup_task)
        warmup_task.add_done_callback(_background_tasks.discard)

    from app.nexus.infrastructure import window_events
    window_events.start()

    from app.services.system_notification_watcher import watch_system_notifications
    notif_task = asyncio.create_task(watch_system_notifications())
    _background_tasks.add(notif_task)
    notif_task.add_done_callback(_background_tasks.discard)

    from app.services.ollama_keeper import keep_ollama_running
    ollama_task = asyncio.create_task(keep_ollama_running(ollama_url))
    _background_tasks.add(ollama_task)
    ollama_task.add_done_callback(_background_tasks.discard)

    from app.services.redis_keeper import keep_redis_running
    redis_task = asyncio.create_task(keep_redis_running())
    _background_tasks.add(redis_task)
    redis_task.add_done_callback(_background_tasks.discard)

    from app.services.laptop_watch import watch_windows
    watch_task = asyncio.create_task(watch_windows())
    _background_tasks.add(watch_task)
    watch_task.add_done_callback(_background_tasks.discard)

    from app.services.ambient_briefing_service import watch_ambient_briefings
    ambient_task = asyncio.create_task(watch_ambient_briefings())
    _background_tasks.add(ambient_task)
    ambient_task.add_done_callback(_background_tasks.discard)

    from app.services.contact_date_reminder_service import watch_contact_date_reminders
    contact_reminder_task = asyncio.create_task(watch_contact_date_reminders())
    _background_tasks.add(contact_reminder_task)
    contact_reminder_task.add_done_callback(_background_tasks.discard)

    from app.services.scheduled_task_runner import watch_scheduled_tasks
    scheduled_task = asyncio.create_task(watch_scheduled_tasks())
    _background_tasks.add(scheduled_task)
    scheduled_task.add_done_callback(_background_tasks.discard)

    from app.services.gmail_watcher import watch_gmail
    gmail_task = asyncio.create_task(watch_gmail())
    _background_tasks.add(gmail_task)
    gmail_task.add_done_callback(_background_tasks.discard)

    yield

    # Shutdown: close pools/clients gracefully
    ollama_task.cancel()
    redis_task.cancel()
    watch_task.cancel()
    window_events.stop()
    notif_task.cancel()
    ambient_task.cancel()
    contact_reminder_task.cancel()
    scheduled_task.cancel()
    gmail_task.cancel()
    await close_qdrant_client()
