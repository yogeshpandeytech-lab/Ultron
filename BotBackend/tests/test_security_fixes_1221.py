"""Security fixes of 2026-12-21: speech needs a login, and tokens never reach the uvicorn log."""
import logging

from app.core.logging_config import AccessTokenRedactingFilter


def test_transcribe_requires_a_login():
    from app.api.v1 import speech
    from app.core.middleware.jwt_handler import get_current_user

    route = next(r for r in speech.router.routes if getattr(r, "path", "").endswith("/transcribe"))
    calls = [d.call for d in route.dependant.dependencies]
    assert get_current_user in calls


def test_websocket_handshake_line_is_redacted():
    record = logging.LogRecord(
        "uvicorn.error", logging.INFO, __file__, 1,
        '%s - "WebSocket %s" %d',
        ("127.0.0.1:5000", "/ws/nexus?access_token=eyJabc.def.ghi&client_id=x", 403),
        None,
    )
    AccessTokenRedactingFilter().filter(record)
    line = record.getMessage()
    assert "eyJabc" not in line and "access_token=[REDACTED]" in line and "client_id=x" in line


def test_uvicorn_error_logger_has_the_filter():
    from app.core import logging_config

    logging_config._configured = False
    logging_config.configure_logging()
    assert any(isinstance(f, AccessTokenRedactingFilter) for f in logging.getLogger("uvicorn.error").filters)
