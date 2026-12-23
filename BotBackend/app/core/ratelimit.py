"""Generic Redis-based rate limiter — fixed-window counter via INCR + EXPIRE.
Safe across multiple workers/replicas (Redis is the single source of truth).
Used by: global IP middleware, per-endpoint limiter (app.api.deps.rate_limit),
auth brute-force guards, chat quota (existing)."""
import ipaddress
import logging
import time

from starlette.requests import Request

from app.config import settings
from app.core.redis_client import get_redis
from app.core.exceptions  import RateLimitedError

logger = logging.getLogger(__name__)


# Fallback counters used only while Redis is down: key -> (window start, count). One process only.
_memory_windows: dict[str, tuple[float, int]] = {}
_MEMORY_MAX_KEYS = 10_000


def _count_in_memory(key: str, window_seconds: int) -> int:
    now = time.monotonic()
    started, count = _memory_windows.get(key, (now, 0))
    if now - started >= window_seconds:
        started, count = now, 0
    if len(_memory_windows) >= _MEMORY_MAX_KEYS and key not in _memory_windows:
        # Drop finished windows so the table cannot grow without end.
        for old in [k for k, (s, _) in _memory_windows.items() if now - s >= window_seconds]:
            _memory_windows.pop(old, None)
    _memory_windows[key] = (started, count + 1)
    return count + 1


async def check_rate_limit(
    *,
    key: str,
    limit: int,
    window_seconds: int,
    context: dict | None = None,
    retry_after: int | None = None,
    error_message: str | None = None,
) -> None:
    """Raises RateLimitedError if `key` has exceeded `limit` requests within
    `window_seconds`. `context` is extra structured data for logs only
    (e.g. {"ip": ..., "endpoint": ...}) — never affects the logic.
    `retry_after` (seconds) is surfaced to the client as a Retry-After header."""
    ctx = context or {}
    redis = get_redis()

    try:
        current = await redis.incr(key)
        ttl = await redis.ttl(key)
        if ttl < 0:
            await redis.expire(key, window_seconds)
    except Exception:
        # Redis is down: count in this process instead. Requests still work, but a flood is still
        # stopped (before, every request was allowed while Redis was down).
        current = _count_in_memory(key, window_seconds)
        logger.warning(
            "Rate limiter: Redis unavailable, counting in memory for now",
            extra={"key": key, **ctx},
        )
    logger.debug("check_rate_limit: key=%s, current=%s, limit=%s, window_seconds=%s", key, current, limit, window_seconds)
    if current > limit:
        logger.warning(
            "Rate limit exceeded — request blocked",
            extra={"key": key, "limit": limit, "window_seconds": window_seconds, "current_count": current, **ctx},
        )
        raise RateLimitedError(error_message, retry_after=retry_after or window_seconds)


    # Log when getting close to the limit — useful for spotting abuse before it's blocked
    if current == limit:
        logger.info(
            "Rate limit threshold reached (next request will be blocked)",
            extra={"key": key, "limit": limit, **ctx},
        )
    else:
        logger.debug("Rate limit check passed", extra={"key": key, "current_count": current, "limit": limit, **ctx})



        
class RateLimiter:
    """Legacy wrapper — used by existing chat rate-limiting in deps.py.
    Internally just calls check_rate_limit(). Kept so deps.py doesn't break."""
    def __init__(self, limit: int, window_seconds: int) -> None:
        self.limit = limit
        self.window_seconds = window_seconds

    async def check(self, key: str) -> None:
        await check_rate_limit(key=key, limit=self.limit, window_seconds=self.window_seconds)


# ============================================================
# Client IP resolution (spoof-resistant)
# ============================================================

def _parse_ip(value: str | None):
    if not value:
        return None
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def _peer_is_trusted_proxy(peer_ip) -> bool:
    if peer_ip is None:
        return False
    for cidr in settings.TRUSTED_PROXY_CIDRS:
        try:
            if peer_ip in ipaddress.ip_network(cidr, strict=False):
                return True
        except ValueError:
            continue
    return False


def get_client_ip(request: Request) -> str:
    """The real client IP, resilient to X-Forwarded-For spoofing.

    X-Forwarded-For is trusted ONLY when both hold:
      1. TRUST_PROXY_HEADERS is on, and
      2. the socket peer is inside TRUSTED_PROXY_CIDRS (the request actually
         arrived via our reverse proxy, not straight at the container).

    When behind a trusted proxy, we traverse the X-Forwarded-For chain from
    right to left and pick the right-most UNTRUSTED IP address. Any entries to
    the left could have been forged by an attacker, whereas entries to the right
    are verified trusted proxies.
    """
    peer_ip = _parse_ip(request.client.host) if request.client else None

    if settings.TRUST_PROXY_HEADERS and _peer_is_trusted_proxy(peer_ip):
        forwarded = request.headers.get("X-Forwarded-For")
        if forwarded:
            chain = [p.strip() for p in forwarded.split(",") if p.strip()]
            # Walk right-to-left: the rightmost untrusted IP is the genuine client IP
            for ip_str in reversed(chain):
                candidate = _parse_ip(ip_str)
                if candidate is not None and not _peer_is_trusted_proxy(candidate):
                    return str(candidate)
            # Fallback if entire chain consists of trusted proxy IPs
            if chain:
                first = _parse_ip(chain[0])
                if first is not None:
                    return str(first)

    return str(peer_ip) if peer_ip is not None else "unknown"


# ============================================================
# Per-endpoint enforcement (user id + IP, independent counters)
# ============================================================

async def enforce_rate_limits(*, rule_name: str, rule, user_id: str | None, client_ip: str) -> None:
    """Runs the per-user and per-IP counters for one endpoint. Blocks (raises
    RateLimitedError) as soon as either budget is exceeded."""
    if not settings.RATE_LIMIT_ENABLED:
        return

    # A limit of 0 (or negative) means "no cap for this scope" — skip the check.
    if user_id and rule.user_limit > 0:
        await check_rate_limit(
            key=f"rl:{rule_name}:user:{user_id}",
            limit=rule.user_limit,
            window_seconds=rule.window_seconds,
            retry_after=rule.window_seconds,
            error_message="Too many requests. Please slow down and try again shortly.",
            context={"scope": "user", "rule": rule_name, "user_id": user_id, "ip": client_ip},
        )

    if rule.ip_limit > 0:
        await check_rate_limit(
            key=f"rl:{rule_name}:ip:{client_ip}",
            limit=rule.ip_limit,
            window_seconds=rule.window_seconds,
            retry_after=rule.window_seconds,
            error_message="Too many requests from this network. Please try again shortly.",
            context={"scope": "ip", "rule": rule_name, "ip": client_ip},
        )
