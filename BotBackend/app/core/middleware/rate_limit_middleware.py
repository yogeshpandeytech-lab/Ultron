"""Global IP-based rate limiting — first line of defense against DDoS.
Runs on EVERY request before it reaches any router."""
import logging

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.config import settings
from app.core.ratelimit import check_rate_limit, get_client_ip
from app.core.exceptions  import RateLimitedError

logger = logging.getLogger(__name__)


class GlobalRateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if "/health/" in request.url.path:
            return await call_next(request)   # LBs poll this constantly — never limit it

        client_ip = get_client_ip(request)
        key = f"ratelimit:global:{client_ip}"

        try:
            await check_rate_limit(
                key=key,
                limit=settings.GLOBAL_RATE_LIMIT,
                window_seconds=settings.GLOBAL_RATE_WINDOW_SECONDS,
                context={"ip": client_ip, "path": request.url.path, "method": request.method},
            )
        except RateLimitedError as exc:
            logger.warning(
                "Blocked request — global rate limit",
                extra={"ip": client_ip, "path": request.url.path, "method": request.method},
            )
            return JSONResponse(
                status_code=429,
                content={"error": "rate_limited", "message": str(exc)},
                headers={"Retry-After": str(settings.GLOBAL_RATE_WINDOW_SECONDS)},
            )

        return await call_next(request)