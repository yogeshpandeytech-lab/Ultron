"""Health-check business logic — all dependency probes live here.
health.py (the router) stays thin: it just calls get_health_status()
and shapes the HTTP response (status code, etc)."""
import asyncio
import logging
import time
from typing import Any, Awaitable, Callable
import httpx

import aiosmtplib

from app.config import settings

logger = logging.getLogger(__name__)

CHECK_TIMEOUT_SECONDS = 10

# --- stable error taxonomy: dashboards & alerts match on these, NEVER rename ---
CODE_TIMEOUT = "DEP_TIMEOUT"
CODE_CONNECTION = "DEP_UNREACHABLE"
CODE_AUTH = "DEP_AUTH_FAILED"
CODE_UPSTREAM = "DEP_UPSTREAM_ERROR"
CODE_CONFIG = "DEP_MISCONFIGURED"
CODE_UNKNOWN = "DEP_UNKNOWN"


def _classify(e: Exception) -> tuple[str, int | None]:
    """Map an exception to (stable_code, upstream_http_status | None)."""
    import redis.exceptions as redis_exc

    if isinstance(e, redis_exc.AuthenticationError):
        return CODE_AUTH, None
    if isinstance(e, redis_exc.ConnectionError):
        return CODE_CONNECTION, None
    if isinstance(e, redis_exc.ResponseError):
        return CODE_UPSTREAM, None
    if isinstance(e, aiosmtplib.errors.SMTPAuthenticationError):
        return CODE_AUTH, None
    if isinstance(e, aiosmtplib.errors.SMTPException):
        return CODE_CONNECTION, None
    if isinstance(e, httpx.HTTPStatusError):
        s = e.response.status_code
        return (CODE_AUTH, s) if s in (401, 403) else (CODE_UPSTREAM, s)
    if isinstance(e, httpx.ConnectError | ConnectionError | OSError):
        return CODE_CONNECTION, None
    if isinstance(e, RuntimeError):
        return CODE_CONFIG, None
    return CODE_UNKNOWN, None


async def _timed_check(name: str, fn: Callable[[], Awaitable[None]]) -> dict[str, Any]:
    """Run one dependency probe with timing + timeout + safe error shaping."""
    start = time.perf_counter()
    try:
        await asyncio.wait_for(fn(), timeout=CHECK_TIMEOUT_SECONDS)
        latency_ms = round((time.perf_counter() - start) * 1000)
        logger.debug("Health check passed", extra={"check": name, "latency_ms": latency_ms})
        return {"status": "ok", "message": "Connected successfully", "latency_ms": latency_ms}
    except asyncio.TimeoutError:
        logger.error("Health check timed out", extra={"check": name, "timeout_s": CHECK_TIMEOUT_SECONDS})
        return {
            "status": "fail", "code": CODE_TIMEOUT,
            "message": f"Timed out after {CHECK_TIMEOUT_SECONDS}s", "error": "TimeoutError",
        }
    except Exception as e:  # noqa: BLE001 — a probe must never raise
        code, upstream = _classify(e)
        logger.error(
            "Health check failed",
            extra={"check": name, "code": code, "error": type(e).__name__, "upstream_status": upstream},
            exc_info=True,
        )
        result: dict[str, Any] = {"status": "fail", "code": code, "message": "Unable to connect", "error": type(e).__name__}
        if upstream is not None:
            result["upstream_status"] = upstream
        return result


def _skipped(reason: str) -> dict[str, Any]:
    return {"status": "skipped", "message": reason}


# ----------------------------- dependency probes -----------------------------

async def _check_redis() -> None:
    import redis.asyncio as redis
    r = redis.from_url(settings.REDIS_URL, decode_responses=True)
    try:
        await r.ping()
    finally:
        await r.aclose()


async def _check_nexus() -> None:
    """Verify NEXUS configuration and the shared Redis dependency."""
    required_ttls = (
        settings.NEXUS_COMMAND_TTL,
        settings.NEXUS_RESULT_TTL,
        settings.NEXUS_CONFIRMATION_TTL,
        settings.NEXUS_CLIENT_STATUS_TTL,
    )
    if any(ttl <= 0 for ttl in required_ttls):
        raise RuntimeError("NEXUS TTL configuration must be positive")
    if settings.NEXUS_MAX_ACTIONS_PER_TASK <= 0:
        raise RuntimeError("NEXUS_MAX_ACTIONS_PER_TASK must be positive")
    from app.core.redis_client import get_redis
    await get_redis().ping()


async def _check_database() -> None:
    from sqlalchemy import text
    from app.db.session import engine
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


async def _check_qdrant() -> None:
    if not settings.QDRANT_URL.strip():
        # Embedded mode holds a file lock, so probe through the shared client.
        from app.core.qdrant_client import get_qdrant_client
        await get_qdrant_client().get_collections()
        return
    from qdrant_client import AsyncQdrantClient
    c = AsyncQdrantClient(url=settings.QDRANT_URL, api_key=settings.QDRANT_API_KEY or None)
    try:
        await c.get_collections()
    finally:
        await c.close()


async def _check_groq() -> None:
    if not settings.GROQ_API_KEY:
        raise RuntimeError("GROQ_API_KEY not configured")
    async with httpx.AsyncClient(timeout=CHECK_TIMEOUT_SECONDS) as client:
        r = await client.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {settings.GROQ_API_KEY}"},
        )
        r.raise_for_status()


async def _check_embeddings() -> None:
    if settings.EMBEDDING_PROVIDER == "jina":
        if not settings.JINA_API_KEY:
            raise RuntimeError("JINA_API_KEY not configured")
        async with httpx.AsyncClient(timeout=CHECK_TIMEOUT_SECONDS) as client:
            r = await client.post(
                "https://api.jina.ai/v1/embeddings",
                headers={"Authorization": f"Bearer {settings.JINA_API_KEY}"},
                json={"model": "jina-embeddings-v3", "input": ["ping"]},
            )
            r.raise_for_status()
    elif settings.EMBEDDING_PROVIDER == "bge":
        from app.providers.embeddings.factory import make_embedder
        vectors = await make_embedder().embed(["ping"])
        if len(vectors[0]) != settings.EMBEDDING_DIM:
            raise RuntimeError(f"Embedder dim {len(vectors[0])} != EMBEDDING_DIM {settings.EMBEDDING_DIM}")


async def _check_email() -> None:
    if settings.EMAIL_PROVIDER != "smtp":
        return
    async with aiosmtplib.SMTP(
        hostname=settings.SMTP_HOST, port=settings.SMTP_PORT, timeout=5, start_tls=settings.SMTP_USE_TLS,
    ) as smtp:
        await smtp.login(settings.SMTP_USER, settings.SMTP_PASSWORD)


async def _check_openai() -> None:
    if not settings.OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY not configured")
    async with httpx.AsyncClient(timeout=CHECK_TIMEOUT_SECONDS) as client:
        r = await client.get(
            "https://api.openai.com/v1/models",
            headers={"Authorization": f"Bearer {settings.OPENAI_API_KEY}"},
        )
        r.raise_for_status()


async def _check_gemini() -> None:
    if not settings.GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY not configured")
    async with httpx.AsyncClient(timeout=CHECK_TIMEOUT_SECONDS) as client:
        # The key goes in a header: in the URL it ended up in error logs with the failed request's address.
        r = await client.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            headers={"x-goog-api-key": settings.GEMINI_API_KEY},
        )
        r.raise_for_status()


# --------------------------------- public API ---------------------------------

async def get_health_status() -> tuple[dict[str, Any], bool]:
    """Runs all applicable probes. Returns (checks_dict, is_degraded)."""
    checks: dict[str, dict[str, Any]] = {}
    probes: dict[str, Awaitable[dict[str, Any]]] = {}

    probes["nexus"] = _timed_check("nexus", _check_nexus)

    if settings.SESSION_BACKEND == "redis":
        probes["redis"] = _timed_check("redis", _check_redis)
    else:
        checks["redis"] = _skipped("memory backend")

    if settings.STORE_BACKEND == "sql":
        probes["database"] = _timed_check("database", _check_database)
    else:
        checks["database"] = _skipped("memory backend")

    if settings.VECTORDB_PROVIDER == "qdrant":
        probes["qdrant"] = _timed_check("qdrant", _check_qdrant)
    else:
        checks["qdrant"] = _skipped("memory backend")

    if settings.GROQ_API_KEY:
        probes["groq"] = _timed_check("groq", _check_groq)
    else:
        checks["groq"] = _skipped("dummy provider")

    if settings.EMBEDDING_PROVIDER != "dummy":
        probes["embeddings"] = _timed_check("embeddings", _check_embeddings)
    else:
        checks["embeddings"] = _skipped("dummy provider")

    if settings.EMAIL_PROVIDER == "smtp":
        probes["email"] = _timed_check("email", _check_email)
    else:
        checks["email"] = _skipped("dummy provider")

    if settings.OPENAI_API_KEY:
        probes["openai"] = _timed_check("openai", _check_openai)
    else:
        checks["openai"] = _skipped("dummy provider")

    if settings.GEMINI_API_KEY:
        probes["gemini"] = _timed_check("gemini", _check_gemini)
    else:
        checks["gemini"] = _skipped("dummy provider")

    if probes:
        results = await asyncio.gather(*probes.values())
        checks.update(dict(zip(probes.keys(), results)))

    degraded = any(c["status"] == "fail" for c in checks.values())
    if degraded:
        logger.warning("Service marked DEGRADED", extra={
            "failed_checks": [k for k, v in checks.items() if v["status"] == "fail"],
        })

    return checks, degraded