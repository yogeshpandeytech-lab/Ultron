"""Health endpoints — thin router. All logic lives in services/health_service.py."""
from datetime import datetime, timezone
from typing import Any
from app.api.response_factory import ResponseHandler
from fastapi import APIRouter, Depends, Response, status
from app.config import settings
from app.core.middleware.jwt_handler import get_current_user
from app.services.engine_warmup_service import get_engine_warmup_service
from app.services.routes.health_service import get_health_status

router = APIRouter(tags=["Health"])


@router.get("/health/live")
async def live() -> dict:
    """Process is up. Never checks dependencies."""
    return {
        "status": "ok",
        "app": "ultron",
        "project": settings.PROJECT_NAME,
        "assistant": settings.ASSISTANT_NAME,
    }


@router.get("/health/ready")
async def ready(response: Response) -> dict:
    """Dependencies reachable? Load balancers route traffic on this."""
    checks, degraded = await get_health_status()

    if degraded:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    data= {
            "status": "degraded" if degraded else "ok",
            "service": settings.PROJECT_SLUG,
            "version": settings.APP_VERSION,
            "environment": settings.ENVIRONMENT,
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "checks": checks,
    }
    return ResponseHandler.success(data=data, message="System health analyzed")


@router.get("/health/engines")
async def engines_warmup_status(_user: dict = Depends(get_current_user)) -> dict[str, Any]:
    """Return live sequential startup engine warmup status for the Dashboard HUD."""
    return get_engine_warmup_service().get_snapshot()
