"""Real-time WebSocket execution pipeline telemetry emitter (nexus.pipeline.stage)."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)


async def emit_pipeline_stage(
    *,
    user_id: str | None = None,
    task_id: str,
    task_type: str,
    node: str,
    label: str,
    status: str = "running",
    node_pct: int = 0,
    overall_pct: int = 0,
    subtitle: str = "",
    route: str = "",
    latency_ms: int | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    """Emit a progressive node event over WebSocket so the UI renders each active pipeline step live."""
    try:
        from app.api.v1.nexus import websocket_manager

        payload: dict[str, Any] = {
            "type": "nexus.pipeline.stage",
            "task_id": task_id,
            "task_type": task_type,
            "node": node,
            "label": label,
            "subtitle": subtitle[:180],
            "route": route,
            "status": status,
            "node_pct": max(0, min(100, int(node_pct))),
            "overall_pct": max(0, min(100, int(overall_pct))),
            "latency_ms": latency_ms,
            "timestamp": datetime.now(timezone.utc).strftime("%H:%M:%S"),
        }
        if extra:
            payload.update(extra)

        if user_id:
            await websocket_manager.send_to_user(str(user_id), payload, channel="nexus")
        else:
            for conn in list(websocket_manager._connections.values()):
                if getattr(conn, "channel", None) == "nexus":
                    try:
                        await websocket_manager.send_json(conn, payload)
                    except Exception:
                        pass
    except Exception:
        logger.debug("Pipeline telemetry skipped for node=%s", node, exc_info=True)
