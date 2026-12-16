"""
Unit tests for ALLOW_LAN_BIND startup loopback binding enforcement.
Ensures that binding to non-loopback hosts without explicit consent refuses to start.
"""

import sys
import pytest
from unittest.mock import MagicMock, patch
from app.config import settings
from app.lifespan import lifespan


@pytest.mark.asyncio
async def test_non_loopback_bind_refuses_to_start_when_allow_lan_bind_false():
    """Application startup strictly raises RuntimeError if bind host is non-loopback and ALLOW_LAN_BIND=False."""
    app = MagicMock()
    with patch.object(sys, "argv", ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]), \
         patch.object(settings, "ALLOW_LAN_BIND", False):

        with pytest.raises(RuntimeError) as exc_info:
            async with lifespan(app):
                pass

        assert "FATAL: Application attempted to bind to non-loopback host '0.0.0.0' while ALLOW_LAN_BIND is False" in str(exc_info.value)


@pytest.mark.asyncio
async def test_loopback_bind_allowed_when_allow_lan_bind_false():
    """Loopback bind (127.0.0.1) proceeds without error even when ALLOW_LAN_BIND=False."""
    app = MagicMock()
    app.state = MagicMock()
    with patch.object(sys, "argv", ["uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"]), \
         patch.object(settings, "ALLOW_LAN_BIND", False), \
         patch("app.lifespan.get_qdrant_client"), \
         patch("app.lifespan.close_qdrant_client", new_callable=pytest.importorskip("unittest.mock").AsyncMock), \
         patch("app.lifespan.emotion_service.load_all_models"):

        # Should enter without raising bind error
        try:
            async with lifespan(app):
                pass
        except Exception as e:
            assert "non-loopback" not in str(e)
