"""Plugin secrets (sign-in tokens, plugin keys), kept encrypted with Windows DPAPI.

Why: the plugin sign-in tokens used to sit as plain text in .env. Here they are encrypted with the
Windows account of the person running ULTRON (DPAPI, current-user scope): another Windows user, or
someone who copies the file to another PC, cannot read them.

How it fits:
- data/mcp_servers.json keeps only references like "${MCP_NOTION_MCP_AUTHORIZATION}".
- This file (data/plugin_secrets.dpapi) holds the values; `load_into_environ()` puts them in
  os.environ at startup, where `mcp_manager.resolve_env_ref` reads them.
- On a PC without DPAPI (not Windows) `available()` is False and callers keep using .env.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import threading
from ctypes import wintypes
from pathlib import Path

logger = logging.getLogger(__name__)

_STORE_PATH = Path(__file__).resolve().parents[2] / "data" / "plugin_secrets.dpapi"
_LOCK = threading.Lock()
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def available() -> bool:
    return os.name == "nt"


def _blob(data: bytes) -> _Blob:
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))


def _take(blob: _Blob) -> bytes:
    try:
        return ctypes.string_at(blob.pbData, blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob.pbData)


def protect(data: bytes) -> bytes:
    """Encrypt for the current Windows user."""
    src, out = _blob(data), _Blob()
    if not ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(src), "ULTRON plugin secrets", None, None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out)
    ):
        raise OSError("CryptProtectData failed")
    return _take(out)


def unprotect(data: bytes) -> bytes:
    src, out = _blob(data), _Blob()
    if not ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(src), None, None, None, None, _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out)
    ):
        raise OSError("CryptUnprotectData failed (file made by another Windows user or PC?)")
    return _take(out)


def read_all(path: Path | None = None) -> dict[str, str]:
    path = path or _STORE_PATH
    if not available() or not path.exists():
        return {}
    try:
        return {str(k): str(v) for k, v in json.loads(unprotect(path.read_bytes()).decode("utf-8")).items()}
    except Exception as exc:  # never crash startup over this file; plugins then ask to sign in again
        logger.error("Could not read plugin secrets file %s: %s", path.name, type(exc).__name__)
        return {}


def save(values: dict[str, str], *, remove: list[str] | None = None, path: Path | None = None) -> None:
    """Add/replace these values (and drop the names in `remove`), then write the encrypted file."""
    path = path or _STORE_PATH
    with _LOCK:
        current = read_all(path)
        current.update({k: str(v) for k, v in values.items()})
        for name in remove or []:
            current.pop(name, None)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(protect(json.dumps(current).encode("utf-8")))
        tmp.replace(path)
    os.environ.update({k: str(v) for k, v in values.items()})
    for name in remove or []:
        os.environ.pop(name, None)


def get(name: str) -> str:
    return os.environ.get(name, "")


def load_into_environ(path: Path | None = None) -> int:
    """Startup: put every stored secret into os.environ. Returns how many."""
    values = read_all(path)
    os.environ.update(values)
    return len(values)
