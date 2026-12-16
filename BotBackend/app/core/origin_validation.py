import logging
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from fastapi import WebSocket

from app.config import settings

logger = logging.getLogger(__name__)


def is_origin_allowed(origin: str | None) -> bool:
    if not origin:
        return True  # Native/CLI clients omitting Origin header
    normalized = origin.strip().rstrip("/").lower()
    return any(normalized == allowed.strip().rstrip("/").lower() for allowed in settings.CORS_ORIGINS)


def is_host_allowed(host: str | None) -> bool:
    if not host:
        return True
    # Strip port if present for comparison, or compare full host:port
    normalized = host.strip().lower()
    allowed_normalized = [h.strip().lower() for h in settings.ALLOWED_HOSTS]
    return normalized in allowed_normalized or normalized.split(":")[0] in allowed_normalized


async def validate_websocket_handshake(websocket: WebSocket) -> bool:
    origin = websocket.headers.get("origin")
    host = websocket.headers.get("host")

    # WebSockets connecting from webview or browser must provide an allowed origin
    if origin and not is_origin_allowed(origin):
        logger.warning("Rejected WebSocket connection: untrusted origin '%s'", origin)
        await websocket.close(code=1008, reason="Forbidden origin")
        return False

    if host and not is_host_allowed(host):
        logger.warning("Rejected WebSocket connection: untrusted host '%s'", host)
        await websocket.close(code=1008, reason="Forbidden host")
        return False

    return True


class OriginHostMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        host = request.headers.get("host")
        if host and not is_host_allowed(host):
            logger.warning("Blocked HTTP request: invalid host '%s'", host)
            return JSONResponse(status_code=400, content={"detail": f"Invalid Host header: {host}"})

        origin = request.headers.get("origin")
        if origin and not is_origin_allowed(origin):
            logger.warning("Blocked HTTP request: unauthorized origin '%s'", origin)
            return JSONResponse(status_code=403, content={"detail": f"Unauthorized origin: {origin}"})

        response = await call_next(request)
        return response

