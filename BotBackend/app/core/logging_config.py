"""Central logging setup — call configure_logging() ONCE at app startup, before
anything else. Every existing logger.getLogger(__name__) across the whole app
(providers, services, workers) automatically starts writing here — NO changes
needed to files that already call logger.info/error(..., extra={...}).

Folder layout:
    logs/
    └── YYYY-MM-DD/
        ├── app.log      # everything, INFO and above
        └── errors.log   # ERROR and CRITICAL only — check this first

Folders older than LOG_RETENTION_DAYS are deleted automatically at startup.
"""

import logging
import re
import shutil
import sys
from datetime import date, timedelta
from pathlib import Path

from app.config import settings

LOG_ROOT = Path("logs")
LOG_RETENTION_DAYS = 15


class _ExtraFormatter(logging.Formatter):
    """Appends any extra={...} fields to the log line, and includes full
    traceback for errors — developer sees the WHOLE picture in one place."""

    _STANDARD_KEYS = logging.LogRecord("", 0, "", 0, "", (), None).__dict__.keys()

    def format(self, record: logging.LogRecord) -> str:
        base = super().format(record)
        extras = {k: v for k, v in record.__dict__.items()
                  if k not in self._STANDARD_KEYS and k != "message"}
        if extras:
            base += " | " + " ".join(f"{k}={v!r}" for k, v in extras.items())
        return _redact_line(base)


# Keys in URLs (?key=, &api_key=) and known key shapes, anywhere in the finished line, tracebacks included:
# a failed request's error message carries its full URL, and a Gemini key once reached errors.log that way.
_URL_SECRET = re.compile(r"((?:[?&](?:key|api_key|apikey|access_token|token)=))([^\s&'\"]+)", re.IGNORECASE)
_KEY_SHAPES = re.compile(r"\b(?:AIza[\w\-]{30,}|AQ\.[\w\-]{30,}|gsk_\w{30,}|sk-[\w\-]{20,}|ghp_\w{30,})")


def _redact_line(line: str) -> str:
    return _KEY_SHAPES.sub("[REDACTED]", _URL_SECRET.sub(r"\1[REDACTED]", line))


def _cleanup_old_logs() -> None:
    """Delete date-folders older than LOG_RETENTION_DAYS. Runs once at startup."""
    if not LOG_ROOT.exists():
        return
    cutoff = date.today() - timedelta(days=LOG_RETENTION_DAYS)
    deleted = []
    for folder in LOG_ROOT.iterdir():
        if not folder.is_dir():
            continue
        try:
            folder_date = date.fromisoformat(folder.name)
        except ValueError:
            continue
        if folder_date < cutoff:
            shutil.rmtree(folder, ignore_errors=True)
            deleted.append(folder.name)
    if deleted:
        logging.getLogger(__name__).info(
            "Deleted old log folders", extra={"deleted": deleted, "count": len(deleted)}
        )
        
class AccessTokenRedactingFilter(logging.Filter):
    """Redacts access_token=... and token=... query parameters from uvicorn and app logs."""
    _TOKEN_PATTERN = re.compile(r"((?:access_token|token)=)([^\s&'\"]+)", re.IGNORECASE)

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = self._TOKEN_PATTERN.sub(r"\1[REDACTED]", record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                new_args = []
                for a in record.args:
                    if isinstance(a, str):
                        new_args.append(self._TOKEN_PATTERN.sub(r"\1[REDACTED]", a))
                    else:
                        new_args.append(a)
                record.args = tuple(new_args)
            elif isinstance(record.args, dict):
                record.args = {
                    k: (self._TOKEN_PATTERN.sub(r"\1[REDACTED]", v) if isinstance(v, str) else v)
                    for k, v in record.args.items()
                }
        return True


class _MaxLevelFilter(logging.Filter):
    """app.log only contains INFO/DEBUG/WARNING messages — ERROR and CRITICAL messages are blocked from it. 
    Those only go into errors.log, so the same message isn't written to both files."""
    
    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno < logging.ERROR        


_configured = False

def configure_logging() -> None:
    global _configured
    if _configured:
        return
    _configured = True
    today_dir = LOG_ROOT / date.today().isoformat()
    today_dir.mkdir(parents=True, exist_ok=True)

    fmt = _ExtraFormatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)-35s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    console.setLevel(logging.DEBUG if settings.DEBUG else logging.INFO)

    file_handler = logging.FileHandler(today_dir / "app.log", encoding="utf-8")
    file_handler.setFormatter(fmt)
    file_handler.setLevel(logging.INFO)
    file_handler.addFilter(_MaxLevelFilter())
    
    error_handler = logging.FileHandler(today_dir / "errors.log", encoding="utf-8")
    error_handler.setFormatter(fmt)
    error_handler.setLevel(logging.ERROR)

    token_filter = AccessTokenRedactingFilter()
    console.addFilter(token_filter)
    file_handler.addFilter(token_filter)
    error_handler.addFilter(token_filter)
    logging.getLogger("uvicorn.access").addFilter(token_filter)
    logging.getLogger("uvicorn").addFilter(token_filter)
    # A logger's filter does not run for records from its children, and uvicorn prints the
    # WebSocket handshake line ("WebSocket /ws/nexus?access_token=...") on uvicorn.error.
    logging.getLogger("uvicorn.error").addFilter(token_filter)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        for handler in logging.getLogger(name).handlers:
            handler.addFilter(token_filter)

    root = logging.getLogger()
    root.setLevel(logging.DEBUG if settings.DEBUG else logging.INFO)
    root.handlers.clear()
    root.addHandler(console)
    root.addHandler(file_handler)
    root.addHandler(error_handler)

    # Model client libraries log whole requests (the owner's messages) at DEBUG: keep them at WARNING.
    for noisy in ("httpx", "httpcore", "urllib3", "sqlalchemy.engine", "groq", "openai", "anthropic", "google_genai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    logging.getLogger(__name__).info(
        "Logging configured",
        extra={"log_dir": str(today_dir.resolve()), "retention_days": LOG_RETENTION_DAYS},
    )

    _cleanup_old_logs()