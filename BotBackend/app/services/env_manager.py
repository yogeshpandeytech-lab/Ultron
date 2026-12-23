"""
Dynamic .env and runtime Settings manager for ULTRON (ULT-102).

Security invariants:
- Strictly gated at router level to loopback + AdminDep.
- Keys matching *(KEY|PASSWORD|SECRET|TOKEN|RECOVERY)* (excluding known numeric/URL
  config settings such as *_TOKENS, *_TTL_SECONDS, PASSWORD_RESET_URL) NEVER return
  raw values in snapshots; only masked previews ("****" + last4 if len >= 8 else "****")
  and `is_set: bool` are exposed.
- Inline password inside REDIS_URL is also masked in previews and preserved on sentinel updates.
- Never logs raw variable values.
- Creates `.env.bak` and writes `.env` atomically via temp file + fsync + os.replace.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Any, get_args, get_origin
from urllib.parse import urlparse, urlunparse

from pydantic import TypeAdapter

from app.config import Settings, settings

logger = logging.getLogger(__name__)

CATEGORIES: tuple[str, ...] = (
    "llm_vision",
    "ollama",
    "speech",
    "rag_vector",
    "database_redis",
    "security_network",
    "email",
    "general",
)

CATEGORY_LABELS: dict[str, str] = {
    "llm_vision": "LLM & Vision",
    "ollama": "Local Ollama",
    "speech": "Speech (STT & TTS)",
    "rag_vector": "RAG & Vector DB",
    "database_redis": "Database & Redis",
    "security_network": "Security & Network",
    "email": "Email & SMTP",
    "general": "General & Integrations",
}

UI_CATEGORY_LABELS: dict[str, str] = {
    "llm_vision": "LLM & Vision",
    "ollama": "Ollama",
    "speech": "Speech",
    "rag_vector": "RAG & Vector",
    "database_redis": "Database & Redis",
    "security_network": "Security",
    "email": "Email",
    "general": "General",
    "custom": "Custom",
}

KEY_TO_CATEGORY: dict[str, str] = {
    # llm_vision
    "LLM_PROVIDER": "llm_vision",
    "GROQ_API_KEY": "llm_vision",
    "GROQ_MODEL": "llm_vision",
    "GEMINI_API_KEY": "llm_vision",
    "GEMINI_MODEL": "llm_vision",
    "GEMINI_FALLBACK_MODEL_NAME": "llm_vision",
    "GEMINI_CACHE_TTL_SECONDS": "llm_vision",
    "OPENAI_API_KEY": "llm_vision",
    "OPENAI_MODEL": "llm_vision",
    "MODEL_FALLBACK_CHAIN": "llm_vision",
    "TRANSIENT_RETRY_WAIT_SECONDS": "llm_vision",
    "TRANSLATION_MODEL": "llm_vision",
    "MAX_TRANSLATION_TOKENS": "llm_vision",
    "EMOTION_MODEL": "llm_vision",
    "FASTTEXT_MODEL_PATH": "llm_vision",
    "LANGUAGE_DETECTION_MIN_CONFIDENCE": "llm_vision",
    "HINGLISH_MODEL": "llm_vision",
    "HF_TOKEN": "llm_vision",
    "FREE_LLM_MODELS_BASE_URL": "llm_vision",
    "FREE_LLM_MODELS_API_KEY": "llm_vision",
    "FREE_LLM_MODELS_MODEL": "llm_vision",
    # ollama
    "OLLAMA_HOST": "ollama",
    "OLLAMA_BASE_URL": "ollama",
    "OLLAMA_MODEL": "ollama",
    "OLLAMA_VISION_MODEL": "ollama",
    "OLLAMA_TIMEOUT": "ollama",
    "OLLAMA_KEEP_ALIVE": "ollama",
    "OLLAMA_WARMUP": "ollama",
    # speech
    "DEEPGRAM_API_KEY": "speech",
    "DEEPGRAM_MODEL": "speech",
    "DEEPGRAM_TTS_MODEL": "speech",
    "DEEPGRAM_TIMEOUT_SECONDS": "speech",
    "ELEVENLABS_API_KEY": "speech",
    "ELEVENLABS_STT_MODEL": "speech",
    "ELEVENLABS_TTS_MODEL": "speech",
    "ELEVENLABS_VOICE_ID": "speech",
    "DASHSCOPE_API_KEY": "speech",
    "QWEN_ASR_BASE_URL": "speech",
    "QWEN_ASR_MODEL": "speech",
    "QWEN_TTS_BASE_URL": "speech",
    "QWEN_TTS_MODEL": "speech",
    "FISH_AUDIO_API_KEY": "speech",
    "FISH_SPEECH_BASE_URL": "speech",
    "PARAKEET_BASE_URL": "speech",
    "GEMINI_TTS_MODEL": "speech",
    "GEMINI_TTS_VOICE": "speech",
    "VOICE_STT_MODEL": "speech",
    "VOICE_STT_DEVICE": "speech",
    "VOICE_STT_COMPUTE_TYPE": "speech",
    "VOICE_TTS_ENGLISH_VOICE": "speech",
    "VOICE_TTS_HINDI_VOICE": "speech",
    "MAX_AUDIO_SIZE_IN_MB": "speech",
    # rag_vector
    "VECTORDB_PROVIDER": "rag_vector",
    "QDRANT_URL": "rag_vector",
    "QDRANT_PATH": "rag_vector",
    "QDRANT_COLLECTION_NAME": "rag_vector",
    "QDRANT_API_KEY": "rag_vector",
    "QDRANT_VECTOR_SIZE": "rag_vector",
    "EMBEDDING_DIM": "rag_vector",
    "EMBEDDING_PROVIDER": "rag_vector",
    "EMBEDDING_MODEL_NAME": "rag_vector",
    "EMBEDDING_DENSE_DIM": "rag_vector",
    "EMBEDDING_BATCH_SIZE": "rag_vector",
    "EMBEDDING_MAX_LENGTH": "rag_vector",
    "SEARCH_MODE": "rag_vector",
    "RETRIEVAL_TOP_K": "rag_vector",
    "RETRIEVAL_TOP_K_LIMIT": "rag_vector",
    "PREFETCH_LIMIT": "rag_vector",
    "RERANKER_PROVIDER": "rag_vector",
    "RERANKER_TOP_K_LIMIT": "rag_vector",
    "TOP_K_MOST_MATCHED_CHUNK_LIMIT": "rag_vector",
    "MIN_CHUNK_TOKENS": "rag_vector",
    "MAX_CHUNK_TOKENS": "rag_vector",
    "SENTENCE_SEARCH_WINDOW_TOKENS": "rag_vector",
    "MAX_TABLE_CHUNK_TOKENS": "rag_vector",
    "OVERLAP_WORDS": "rag_vector",
    "SENTENCE_BREAK_OVERLAP_WORDS": "rag_vector",
    "MAX_PDF_SIZE_IN_MB": "rag_vector",
    # database_redis
    "STORE_BACKEND": "database_redis",
    "SESSION_BACKEND": "database_redis",
    "MSSQL_SERVER": "database_redis",
    "MSSQL_DATABASE": "database_redis",
    "MSSQL_USER": "database_redis",
    "MSSQL_PASSWORD": "database_redis",
    "MSSQL_DRIVER": "database_redis",
    "REDIS_URL": "database_redis",
    "REDIS_PASSWORD": "database_redis",
    "MAX_CHAT_HISTORY_TURNS": "database_redis",
    "CHAT_HISTORY_TTL": "database_redis",
    "LEAD_CAPTURED_TTL": "database_redis",
    "MAX_RAW_TURNS": "database_redis",
    "KEEP_RAW_TURNS": "database_redis",
    "AGENT_FEATURE_ISACTIVE_CACHE_TTL_SECONDS": "database_redis",
    "MAX_HISTORY_TURNS": "database_redis",
    # security_network
    "SECRET_KEY": "security_network",
    "JWTISSUER": "security_network",
    "AUDIENCE": "security_network",
    "EXPIRATION_IN_MINUTES": "security_network",
    "ACCESS_TOKEN_TTL_SECONDS": "security_network",
    "REFRESH_TOKEN_TTL_SECONDS": "security_network",
    "PASSWORD_RESET_TTL_SECONDS": "security_network",
    "PASSWORD_RESET_URL": "security_network",
    "WIDGET_TOKEN_TTL_SECONDS": "security_network",
    "ALLOW_LAN_BIND": "security_network",
    "TRUST_PROXY_HEADERS": "security_network",
    "TRUSTED_PROXY_HOPS": "security_network",
    "TRUSTED_PROXY_CIDRS": "security_network",
    "CORS_ORIGINS": "security_network",
    "ALLOWED_HOSTS": "security_network",
    "RATE_LIMIT_ENABLED": "security_network",
    "GLOBAL_RATE_LIMIT": "security_network",
    "GLOBAL_RATE_WINDOW_SECONDS": "security_network",
    "AUTH_RATE_LIMIT": "security_network",
    "AUTH_RATE_WINDOW_SECONDS": "security_network",
    "CHAT_RATE_LIMIT": "security_network",
    "CHAT_RATE_WINDOW_SECONDS": "security_network",
    "CHAT_MESSAGE_LIMIT": "security_network",
    "CHAT_MESSAGE_WINDOW_SECONDS": "security_network",
    "NEXUS_PLAN_TTL": "security_network",
    "NEXUS_COMMAND_TTL": "security_network",
    "NEXUS_CONFIRMATION_TTL": "security_network",
    "NEXUS_MAX_ACTIONS_PER_TASK": "security_network",
    "NEXUS_RESULT_TTL": "security_network",
    "NEXUS_CLIENT_STATUS_TTL": "security_network",
    "DEVICE_AUTH_TIMEOUT_SECONDS": "security_network",
    "REMOTE_SCREEN_MAX_FPS": "security_network",
    "REMOTE_SCREEN_MAX_FRAME_BYTES": "security_network",
    "REMOTE_MSG_RATE_LIMIT": "security_network",
    # email
    "EMAIL_PROVIDER": "email",
    "SMTP_HOST": "email",
    "SMTP_PORT": "email",
    "SMTP_USER": "email",
    "SMTP_PASSWORD": "email",
    "SMTP_FROM_EMAIL": "email",
    "SMTP_USE_TLS": "email",
    "SALES_TEAM_EMAIL": "email",
    "HUMAN_AGENT_EMAIL": "email",
    "MAX_FRUSTRATION_COUNT_FOR_EMAIL_OR_AGENT_CONNECTION": "email",
    # general
    "PROJECT_NAME": "general",
    "ASSISTANT_NAME": "general",
    "OWNER_FULL_NAME": "general",
    "PROJECT_SLUG": "general",
    "APP_VERSION": "general",
    "ENVIRONMENT": "general",
    "DEBUG": "general",
    "BIRTHDAY_NUDGES_ENABLED": "general",
    "PUBLIC_BASE_URL": "general",
    "DOTNET_API_BASE_URL": "general",
    "DOTNET_API_KEY": "general",
    "DOTNET_API_TIMEOUT_SECONDS": "general",
}

EXCLUDED_SETTINGS_FIELDS: set[str] = {
    "APP_DIR",
    "RATE_LIMIT_DEFAULT",
    "RATE_LIMITS",
}

SECRET_KEY_PATTERN = re.compile(r"(KEY|PASSWORD|SECRET|TOKEN|RECOVERY)", re.IGNORECASE)
NON_SECRET_CONFIG_KEYS: set[str] = {
    "MIN_CHUNK_TOKENS",
    "MAX_CHUNK_TOKENS",
    "SENTENCE_SEARCH_WINDOW_TOKENS",
    "MAX_TABLE_CHUNK_TOKENS",
    "MAX_TRANSLATION_TOKENS",
    "ACCESS_TOKEN_TTL_SECONDS",
    "REFRESH_TOKEN_TTL_SECONDS",
    "PASSWORD_RESET_TTL_SECONDS",
    "PASSWORD_RESET_URL",
    "WIDGET_TOKEN_TTL_SECONDS",
}

VALID_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
LOOPBACK_HOSTS: set[str] = {"127.0.0.1", "localhost", "::1"}

HTTP_URL_FIELDS: dict[str, bool] = {
    # key -> allow_empty
    "OLLAMA_HOST": False,
    "OLLAMA_BASE_URL": False,
    "QDRANT_URL": True,
    "PASSWORD_RESET_URL": True,
    "PUBLIC_BASE_URL": True,
    "DOTNET_API_BASE_URL": True,
    "FREE_LLM_MODELS_BASE_URL": True,
    "QWEN_ASR_BASE_URL": True,
    "QWEN_TTS_BASE_URL": True,
    "FISH_SPEECH_BASE_URL": True,
    "PARAKEET_BASE_URL": True,
    "JWTISSUER": True,
}

POSITIVE_INT_FIELDS: set[str] = {
    "EXPIRATION_IN_MINUTES",
    "ACCESS_TOKEN_TTL_SECONDS",
    "REFRESH_TOKEN_TTL_SECONDS",
    "PASSWORD_RESET_TTL_SECONDS",
    "WIDGET_TOKEN_TTL_SECONDS",
    "MAX_AUDIO_SIZE_IN_MB",
    "MAX_PDF_SIZE_IN_MB",
    "NEXUS_MAX_ACTIONS_PER_TASK",
    "REMOTE_SCREEN_MAX_FPS",
    "REMOTE_SCREEN_MAX_FRAME_BYTES",
    "REMOTE_MSG_RATE_LIMIT",
}

POSITIVE_FLOAT_FIELDS: set[str] = {
    "OLLAMA_TIMEOUT",
    "DEEPGRAM_TIMEOUT_SECONDS",
    "DEVICE_AUTH_TIMEOUT_SECONDS",
    "DOTNET_API_TIMEOUT_SECONDS",
}

PORT_FIELDS: set[str] = {"SMTP_PORT"}


def is_secret_key(key: str) -> bool:
    """Return True if an environment key holds a credential/secret that must be masked."""
    upper = key.upper()
    if upper in NON_SECRET_CONFIG_KEYS:
        return False
    return bool(SECRET_KEY_PATTERN.search(upper))


def mask_secret_value(raw: str | None) -> str:
    """Mask a secret value: '****' + last 4 chars when len >= 8, else '****', or '' when unset."""
    if not raw:
        return ""
    text = str(raw)
    if len(text) >= 8:
        return "****" + text[-4:]
    return "****"


def is_secret_sentinel(value: Any) -> bool:
    """Return True when a submitted secret value indicates 'keep existing secret'."""
    if value is None:
        return True
    if isinstance(value, str):
        stripped = value.strip()
        if stripped in {"", "__KEEP__", "__MASKED__"} or stripped.startswith("****"):
            return True
        if "(configured)" in stripped and stripped[0] in {"•", "*", "●"}:
            return True
        if len(stripped) >= 4 and all(ch in {"•", "*", "●"} for ch in stripped):
            return True
    return False


def _mask_redis_url_preview(raw_url: str) -> str:
    """Mask password component inside a Redis URL while keeping scheme/host/port/db readable."""
    if not raw_url:
        return ""
    try:
        parsed = urlparse(raw_url)
        if not parsed.password:
            return raw_url
        user = parsed.username or ""
        host = parsed.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port_part = f":{parsed.port}" if parsed.port else ""
        netloc = f"{user}:****@{host}{port_part}"
        return urlunparse((parsed.scheme, netloc, parsed.path, parsed.params, parsed.query, parsed.fragment))
    except Exception:
        return "****"


def get_ollama_base_url(settings_obj: Settings | None = None) -> str:
    """Resolve active Ollama base URL honoring either OLLAMA_BASE_URL or OLLAMA_HOST."""
    cfg = settings_obj or settings
    default_url = "http://127.0.0.1:11434"
    base = (getattr(cfg, "OLLAMA_BASE_URL", "") or "").strip()
    host = (getattr(cfg, "OLLAMA_HOST", "") or "").strip()
    if base and base != default_url:
        return base.rstrip("/")
    if host:
        return host.rstrip("/")
    return (base or default_url).rstrip("/")


@dataclass
class _ExampleMeta:
    description: str = ""
    default_value: str = ""


def _parse_env_assignment(line: str) -> tuple[str, str] | None:
    """Parse a single non-comment .env line into (key, unquoted_value)."""
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    if stripped.startswith("export "):
        stripped = stripped[len("export "):].lstrip()
    if "=" not in stripped:
        return None
    key, raw_rhs = stripped.split("=", 1)
    key = key.strip()
    if not key or not VALID_ENV_KEY_RE.match(key):
        return None

    rhs = raw_rhs.strip()
    if not rhs:
        return key, ""

    # Handle double-quoted or single-quoted values while stripping trailing inline comments
    if rhs[0] in ('"', "'"):
        quote = rhs[0]
        chars: list[str] = []
        escaped = False
        for ch in rhs[1:]:
            if escaped:
                if quote == '"' and ch == "n":
                    chars.append("\n")
                elif quote == '"' and ch == "r":
                    chars.append("\r")
                else:
                    chars.append(ch)
                escaped = False
                continue
            if ch == "\\" and quote == '"':
                escaped = True
                continue
            if ch == quote:
                break
            chars.append(ch)
        return key, "".join(chars)

    # Unquoted: strip inline comment preceded by whitespace
    val_parts: list[str] = []
    for idx, ch in enumerate(rhs):
        if ch == "#" and idx > 0 and rhs[idx - 1].isspace():
            break
        val_parts.append(ch)
    return key, "".join(val_parts).strip()


def _parse_env_file(path: Path) -> dict[str, str]:
    """Read key->value pairs from a .env file without mutating os.environ."""
    if not path.exists():
        return {}
    result: dict[str, str] = {}
    text = path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        parsed = _parse_env_assignment(line)
        if parsed is not None:
            k, v = parsed
            result[k] = v
    return result


def _parse_env_example(path: Path) -> dict[str, _ExampleMeta]:
    """Extract documented keys, inline/header comments, and example values from .env.example."""
    meta: dict[str, _ExampleMeta] = {}
    if not path.exists():
        return meta
    pending_comments: list[str] = []
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = raw_line.strip()
        if not stripped:
            pending_comments.clear()
            continue
        if stripped.startswith("#"):
            comment_body = stripped.lstrip("#").strip()
            if comment_body and not set(comment_body).issubset({"=", "-", " "}):
                pending_comments.append(comment_body)
            continue
        parsed = _parse_env_assignment(raw_line)
        if parsed is None:
            pending_comments.clear()
            continue
        k, val = parsed
        inline_comment = ""
        if "#" in raw_line:
            _, after_eq = raw_line.split("=", 1)
            for idx, ch in enumerate(after_eq):
                if ch == "#" and idx > 0 and after_eq[idx - 1].isspace():
                    # ensure not inside quotes (heuristic: even quote count before #)
                    prefix = after_eq[:idx]
                    if prefix.count('"') % 2 == 0 and prefix.count("'") % 2 == 0:
                        inline_comment = after_eq[idx + 1:].strip()
                        break
        desc_parts = [c for c in pending_comments[-2:] if c]
        if inline_comment:
            desc_parts.append(inline_comment)
        meta[k] = _ExampleMeta(description=" | ".join(desc_parts), default_value=val)
        pending_comments.clear()
    return meta


def _serialize_env_value(value: str) -> str:
    """Format a string safely as a single-line .env value."""
    if value == "":
        return ""
    needs_quotes = (
        any(ch.isspace() for ch in value)
        or "#" in value
        or '"' in value
        or "'" in value
        or "$" in value
    )
    if not needs_quotes:
        return value
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _infer_value_type(key: str, annotation: Any) -> str:
    if key in HTTP_URL_FIELDS or key == "REDIS_URL":
        return "url"
    if annotation is bool:
        return "bool"
    if annotation is int:
        return "int"
    if annotation is float:
        return "float"
    origin = get_origin(annotation)
    if origin in (list, dict):
        return "json"
    return "string"


def _parse_bool_strict_or_common(key: str, raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    if key == "ALLOW_LAN_BIND":
        raise ValueError("ALLOW_LAN_BIND must be an explicit boolean (true/false).")
    if isinstance(raw, (int, float)):
        raise ValueError(f"{key} must be a boolean.")
    if isinstance(raw, str):
        norm = raw.strip().lower()
        if key == "DEBUG":
            normalized = Settings.normalize_debug_value(norm)
            if isinstance(normalized, bool):
                return normalized
        if norm in {"true", "1", "yes", "on"}:
            return True
        if norm in {"false", "0", "no", "off"}:
            return False
    raise ValueError(f"{key} must be a boolean (true/false).")


def _validate_http_url(key: str, raw_url: str, *, allow_empty: bool) -> list[str]:
    warnings: list[str] = []
    cleaned = raw_url.strip()
    if not cleaned:
        if allow_empty:
            return warnings
        raise ValueError(f"{key} cannot be empty.")

    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"{key} must be a valid http:// or https:// URL.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"{key} has an invalid port.") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError(f"{key} port must be between 1 and 65535.")

    if key in {"OLLAMA_HOST", "OLLAMA_BASE_URL"}:
        host = parsed.hostname.lower()
        if host not in LOOPBACK_HOSTS:
            msg = (
                f"SECURITY WARNING: {key} points to non-loopback host '{host}'. "
                f"Local Ollama inference should bind strictly to 127.0.0.1/localhost."
            )
            logger.warning("SECURITY WARNING: %s configured with non-loopback hostname '%s'", key, host)
            warnings.append(msg)
    return warnings


def _validate_redis_url(raw_url: str) -> None:
    cleaned = raw_url.strip()
    if not cleaned:
        raise ValueError("REDIS_URL cannot be empty.")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"redis", "rediss", "unix"}:
        raise ValueError("REDIS_URL must use redis://, rediss://, or unix:// scheme.")
    if parsed.scheme.lower() in {"redis", "rediss"} and not parsed.hostname:
        raise ValueError("REDIS_URL must include a valid hostname.")


class EnvManager:
    """Thread-safe manager for inspecting, validating, persisting, and hot-reloading BotBackend/.env."""

    def __init__(
        self,
        *,
        env_path: Path | None = None,
        env_example_path: Path | None = None,
        settings_obj: Settings | None = None,
    ) -> None:
        backend_root = (settings_obj or settings).APP_DIR.parent
        self.env_path: Path = env_path or (backend_root / ".env")
        self.env_example_path: Path = env_example_path or (backend_root / ".env.example")
        self.settings_obj: Settings = settings_obj or settings
        self._lock = RLock()

    @property
    def backup_path(self) -> Path:
        return self.env_path.with_name(".env.bak")

    def _collect_schema_keys(self, example_meta: dict[str, _ExampleMeta]) -> list[str]:
        seen: set[str] = set()
        ordered: list[str] = []
        for k in KEY_TO_CATEGORY:
            if k not in seen:
                seen.add(k)
                ordered.append(k)
        for k in Settings.model_fields:
            if k not in EXCLUDED_SETTINGS_FIELDS and k not in seen:
                seen.add(k)
                ordered.append(k)
        for k in example_meta:
            if k not in EXCLUDED_SETTINGS_FIELDS and k not in seen:
                seen.add(k)
                ordered.append(k)
        return ordered

    def _format_effective_value_str(self, key: str, env_map: dict[str, str], example_meta: dict[str, _ExampleMeta]) -> tuple[str, bool]:
        if key in env_map:
            return env_map[key], True
        if hasattr(self.settings_obj, key):
            val = getattr(self.settings_obj, key)
            if val is None:
                return "", False
            if isinstance(val, bool):
                return ("true" if val else "false"), False
            if isinstance(val, (list, dict)):
                return json.dumps(val), False
            return str(val), False
        if key in example_meta:
            return example_meta[key].default_value, False
        return "", False

    def get_snapshot(self) -> dict[str, Any]:
        """Return categorized schema + current values with all secrets strictly masked."""
        with self._lock:
            env_map = _parse_env_file(self.env_path)
            example_meta = _parse_env_example(self.env_example_path)
            known_keys = self._collect_schema_keys(example_meta)
            known_set = set(known_keys)

            categories: dict[str, list[dict[str, Any]]] = {cat: [] for cat in CATEGORIES}
            warnings: list[str] = []

            for key in known_keys:
                category = KEY_TO_CATEGORY.get(key, "general")
                field_info = Settings.model_fields.get(key)
                annotation = field_info.annotation if field_info else str
                value_type = _infer_value_type(key, annotation)
                raw_str, in_env = self._format_effective_value_str(key, env_map, example_meta)
                secret = is_secret_key(key)

                var_warning: str | None = None
                if key in {"OLLAMA_HOST", "OLLAMA_BASE_URL"} and raw_str:
                    parsed = urlparse(raw_str.strip())
                    host = (parsed.hostname or "").lower()
                    if host and host not in LOOPBACK_HOSTS:
                        var_warning = (
                            f"{key} points to non-loopback host '{host}'. "
                            "Personal ULTRON recommends 127.0.0.1/localhost."
                        )
                        warnings.append(var_warning)

                if secret:
                    display_value = mask_secret_value(raw_str)
                    is_set = bool(raw_str)
                elif key == "REDIS_URL":
                    display_value = _mask_redis_url_preview(raw_str)
                    is_set = bool(raw_str)
                else:
                    display_value = raw_str
                    is_set = raw_str != ""

                item_entry = {
                    "key": key,
                    "category": category,
                    "value": display_value,
                    "value_type": value_type,
                    "is_secret": secret,
                    "is_set": is_set,
                    "is_configured": is_set,
                    "in_env_file": in_env,
                    "is_custom": False,
                    "description": example_meta.get(key, _ExampleMeta()).description,
                    "warning": var_warning,
                }
                categories[category].append(item_entry)

            custom_vars: list[dict[str, Any]] = []
            for key, raw_str in env_map.items():
                if key in known_set or key in EXCLUDED_SETTINGS_FIELDS:
                    continue
                secret = is_secret_key(key)
                is_set_custom = bool(raw_str)
                custom_vars.append({
                    "key": key,
                    "category": "custom",
                    "value": mask_secret_value(raw_str) if secret else raw_str,
                    "value_type": "string",
                    "is_secret": secret,
                    "is_set": is_set_custom,
                    "is_configured": is_set_custom,
                    "in_env_file": True,
                    "is_custom": True,
                    "description": "Custom environment variable",
                    "warning": None,
                })

            flat_entries: list[dict[str, Any]] = []
            for cat_key in CATEGORIES:
                ui_cat = UI_CATEGORY_LABELS.get(cat_key, cat_key)
                for entry in categories[cat_key]:
                    flat_entries.append({**entry, "category": ui_cat})
            for entry in custom_vars:
                flat_entries.append({**entry, "category": UI_CATEGORY_LABELS["custom"]})

            return {
                "env_path": str(self.env_path),
                "env_exists": self.env_path.exists(),
                "localhost_only": True,
                "categories": categories,
                "category_labels": CATEGORY_LABELS,
                "custom_vars": custom_vars,
                "entries": flat_entries,
                "warnings": warnings,
            }

    def _validate_and_coerce(
        self,
        key: str,
        raw_value: Any,
        existing_env: dict[str, str],
        *,
        clear: bool = False,
    ) -> tuple[str, Any, list[str]]:
        """Validate a single variable update and return (env_str, typed_settings_val, warnings)."""
        if not VALID_ENV_KEY_RE.match(key):
            raise ValueError(f"Invalid environment variable name: '{key}'.")
        if key in EXCLUDED_SETTINGS_FIELDS:
            raise ValueError(f"'{key}' is read-only and cannot be modified via API.")

        if isinstance(raw_value, str) and ("\n" in raw_value or "\r" in raw_value):
            raise ValueError(f"Value for '{key}' cannot contain newline characters.")

        secret = is_secret_key(key)
        if clear:
            serialized = ""
            typed_val = self._coerce_to_settings_type(key, "")
            return serialized, typed_val, []

        if secret and is_secret_sentinel(raw_value):
            # Preserve existing .env value untouched (or empty string if never set)
            existing_val = existing_env.get(key)
            if existing_val is None and hasattr(self.settings_obj, key):
                curr = getattr(self.settings_obj, key)
                existing_val = "" if curr is None else str(curr)
            preserved = existing_val or ""
            return preserved, self._coerce_to_settings_type(key, preserved), []

        # Special preservation for REDIS_URL if password slot contains masked '****'
        if key == "REDIS_URL" and isinstance(raw_value, str) and ":****@" in raw_value:
            existing_redis = existing_env.get("REDIS_URL") or getattr(self.settings_obj, "REDIS_URL", "")
            if existing_redis:
                old_parsed = urlparse(existing_redis)
                new_parsed = urlparse(raw_value.strip())
                if old_parsed.password:
                    user = new_parsed.username or old_parsed.username or ""
                    host = new_parsed.hostname or ""
                    if ":" in host and not host.startswith("["):
                        host = f"[{host}]"
                    port_part = f":{new_parsed.port}" if new_parsed.port else ""
                    netloc = f"{user}:{old_parsed.password}@{host}{port_part}"
                    raw_value = urlunparse((
                        new_parsed.scheme,
                        netloc,
                        new_parsed.path,
                        new_parsed.params,
                        new_parsed.query,
                        new_parsed.fragment,
                    ))

        warnings: list[str] = []
        field_info = Settings.model_fields.get(key)
        annotation = field_info.annotation if field_info else None

        if key == "ALLOW_LAN_BIND":
            parsed_bool = _parse_bool_strict_or_common(key, raw_value)
            serialized = "true" if parsed_bool else "false"
            return serialized, parsed_bool, warnings

        if annotation is bool:
            parsed_bool = _parse_bool_strict_or_common(key, raw_value)
            serialized = "true" if parsed_bool else "false"
            return serialized, parsed_bool, warnings

        if annotation is int:
            if isinstance(raw_value, bool):
                raise ValueError(f"{key} must be an integer, not a boolean.")
            try:
                if isinstance(raw_value, float) and not raw_value.is_integer():
                    raise ValueError(f"{key} must be an integer.")
                parsed_int = int(str(raw_value).strip()) if isinstance(raw_value, str) else int(raw_value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key} must be a valid integer.") from exc
            if key in PORT_FIELDS and not (1 <= parsed_int <= 65535):
                raise ValueError(f"{key} must be a valid TCP port (1-65535).")
            if key in POSITIVE_INT_FIELDS and parsed_int <= 0:
                raise ValueError(f"{key} must be greater than 0.")
            return str(parsed_int), parsed_int, warnings

        if annotation is float:
            if isinstance(raw_value, bool):
                raise ValueError(f"{key} must be a number, not a boolean.")
            try:
                parsed_float = float(str(raw_value).strip()) if isinstance(raw_value, str) else float(raw_value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key} must be a valid floating-point number.") from exc
            if not math.isfinite(parsed_float):
                raise ValueError(f"{key} must be a finite number.")
            if key in POSITIVE_FLOAT_FIELDS and parsed_float <= 0:
                raise ValueError(f"{key} must be greater than 0.")
            return str(parsed_float), parsed_float, warnings

        origin = get_origin(annotation)
        if origin is list:
            elem_args = get_args(annotation)
            if isinstance(raw_value, list):
                parsed_list = [str(item) for item in raw_value]
            elif isinstance(raw_value, str):
                text = raw_value.strip()
                if not text:
                    parsed_list = []
                elif text.startswith("["):
                    try:
                        loaded = json.loads(text)
                    except json.JSONDecodeError as exc:
                        raise ValueError(f"{key} must be a valid JSON list.") from exc
                    if not isinstance(loaded, list):
                        raise ValueError(f"{key} must be a JSON list.")
                    parsed_list = [str(item) for item in loaded]
                else:
                    parsed_list = [part.strip() for part in text.split(",") if part.strip()]
            else:
                raise ValueError(f"{key} must be a list of strings.")
            if elem_args:
                TypeAdapter(annotation).validate_python(parsed_list)
            return json.dumps(parsed_list), parsed_list, warnings

        # String / URL / custom fields
        if raw_value is None:
            str_val = ""
        elif isinstance(raw_value, bool):
            str_val = "true" if raw_value else "false"
        else:
            str_val = str(raw_value).strip() if not secret else str(raw_value)

        if key in HTTP_URL_FIELDS:
            warnings.extend(_validate_http_url(key, str_val, allow_empty=HTTP_URL_FIELDS[key]))
        elif key == "REDIS_URL":
            _validate_redis_url(str_val)

        return str_val, str_val, warnings

    def _coerce_to_settings_type(self, key: str, raw_str: str) -> Any:
        field_info = Settings.model_fields.get(key)
        if not field_info:
            return raw_str
        annotation = field_info.annotation
        if annotation is bool:
            if key == "DEBUG":
                norm = Settings.normalize_debug_value(raw_str)
                if isinstance(norm, bool):
                    return norm
            return str(raw_str).strip().lower() in {"true", "1", "yes", "on"}
        if annotation is int:
            return int(raw_str.strip()) if raw_str.strip() else getattr(self.settings_obj, key, 0)
        if annotation is float:
            return float(raw_str.strip()) if raw_str.strip() else getattr(self.settings_obj, key, 0.0)
        if get_origin(annotation) is list:
            text = raw_str.strip()
            if text.startswith("["):
                return json.loads(text)
            if not text:
                return []
            return [p.strip() for p in text.split(",") if p.strip()]
        return raw_str

    def _write_env_atomic(self, updated_pairs: dict[str, str], remove_keys: set[str] | None = None) -> None:
        """Create .env.bak if .env exists, then atomically write updated .env preserving comments/order."""
        self.env_path.parent.mkdir(parents=True, exist_ok=True)

        existing_lines: list[str] = []
        if self.env_path.exists():
            raw_existing = self.env_path.read_text(encoding="utf-8", errors="replace")
            existing_lines = raw_existing.splitlines()
            # Atomic backup write to .env.bak
            bak_tmp = tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.env_path.parent,
                delete=False,
                prefix=".env.bak.tmp.",
            )
            try:
                bak_tmp.write(raw_existing)
                bak_tmp.flush()
                os.fsync(bak_tmp.fileno())
                bak_tmp.close()
                os.replace(bak_tmp.name, self.backup_path)
            except Exception:
                try:
                    bak_tmp.close()
                except Exception:
                    pass
                if os.path.exists(bak_tmp.name):
                    os.unlink(bak_tmp.name)
                raise

        remaining = dict(updated_pairs)
        new_lines: list[str] = []
        for line in existing_lines:
            parsed = _parse_env_assignment(line)
            if parsed is None:
                new_lines.append(line)
                continue
            k, _ = parsed
            if remove_keys and k in remove_keys:
                continue
            if k in remaining:
                serialized = _serialize_env_value(remaining.pop(k))
                new_lines.append(f"{k}={serialized}")
            else:
                new_lines.append(line)

        if remaining:
            if new_lines and new_lines[-1].strip() != "":
                new_lines.append("")
            for k, v in remaining.items():
                new_lines.append(f"{k}={_serialize_env_value(v)}")

        final_content = "\n".join(new_lines) + "\n"
        tmp = tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=self.env_path.parent,
            delete=False,
            prefix=".env.tmp.",
        )
        try:
            tmp.write(final_content)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            os.replace(tmp.name, self.env_path)
        except Exception:
            try:
                tmp.close()
            except Exception:
                pass
            if os.path.exists(tmp.name):
                os.unlink(tmp.name)
            raise

    def _apply_to_runtime(self, parsed_updates: dict[str, tuple[str, Any]]) -> None:
        """Apply updated values to os.environ and live settings singleton in-place."""
        for key, (env_str, typed_val) in parsed_updates.items():
            os.environ[key] = env_str
            if key in Settings.model_fields:
                setattr(self.settings_obj, key, typed_val)

    @staticmethod
    def refresh_provider_caches(*, reload_models: bool = True) -> None:
        """Clear cached provider singletons so updated keys/models take effect immediately."""
        try:
            from app.api.deps import get_deepgram_provider, get_dotnet_client
            get_deepgram_provider.cache_clear()
            get_dotnet_client.cache_clear()
        except Exception as exc:
            logger.debug("Provider cache clear skipped: %s", exc)

        if reload_models:
            try:
                from app.services.model_router_service import get_model_router_service
                get_model_router_service().reload()
            except Exception as exc:
                logger.debug("Model router reload skipped: %s", exc)

    def update_env(
        self,
        *,
        updates: dict[str, Any] | None = None,
        custom_vars: dict[str, Any] | None = None,
        clear_keys: list[str] | None = None,
        delete_keys: list[str] | None = None,
        reload_models: bool = True,
    ) -> dict[str, Any]:
        """Validate, backup, atomically persist, and hot-reload environment settings."""
        with self._lock:
            existing_env = _parse_env_file(self.env_path)
            if delete_keys:
                self._delete_custom_keys(delete_keys, existing_env)
                existing_env = _parse_env_file(self.env_path)
            combined: dict[str, Any] = {}
            if updates:
                combined.update(updates)
            if custom_vars:
                combined.update(custom_vars)
            clear_set = set(clear_keys or [])
            for ck in clear_set:
                if ck not in combined:
                    combined[ck] = ""

            if not combined and delete_keys:
                self.refresh_provider_caches(reload_models=reload_models)
                snapshot = self.get_snapshot()
                return {
                    "updated_keys": sorted(delete_keys),
                    "deleted_keys": sorted(delete_keys),
                    "reloaded": True,
                    "warnings": [],
                    "entries": snapshot["entries"],
                    "snapshot": snapshot,
                }
            if not combined:
                return {
                    "updated_keys": [],
                    "warnings": [],
                    "snapshot": self.get_snapshot(),
                }

            parsed_results: dict[str, tuple[str, Any]] = {}
            env_to_write: dict[str, str] = {}
            warnings: list[str] = []

            for key, raw_val in combined.items():
                env_str, typed_val, key_warnings = self._validate_and_coerce(
                    key,
                    raw_val,
                    existing_env,
                    clear=(key in clear_set),
                )
                warnings.extend(key_warnings)
                parsed_results[key] = (env_str, typed_val)
                # Only persist if value changed or key wasn't purely sentinel-preserved when absent
                if key in existing_env or not (is_secret_key(key) and is_secret_sentinel(raw_val) and key not in clear_set):
                    env_to_write[key] = env_str

            if env_to_write:
                self._write_env_atomic(env_to_write)
            self._apply_to_runtime(parsed_results)
            self.refresh_provider_caches(reload_models=reload_models)

            # Never log raw values; log key names only
            logger.info("Updated environment configuration keys: %s", sorted(parsed_results.keys()))
            snapshot = self.get_snapshot()
            return {
                "updated_keys": sorted(parsed_results.keys()),
                "reloaded": True,
                "requires_restart_keys": [],
                "warnings": warnings,
                "entries": snapshot["entries"],
                "snapshot": snapshot,
            }

    def _delete_custom_keys(self, keys: list[str], existing_env: dict[str, str]) -> None:
        """Remove custom variables from .env entirely (built-in settings can only be cleared)."""
        known = set(self._collect_schema_keys(_parse_env_example(self.env_example_path)))
        wanted = {str(k).strip() for k in keys if str(k).strip()}
        built_in = sorted(k for k in wanted if k in known or k in Settings.model_fields)
        if built_in:
            raise ValueError(
                f"{', '.join(built_in)} is a built-in setting and cannot be deleted; clear its value instead."
            )
        present = {k for k in wanted if k in existing_env}
        if not present:
            return
        self._write_env_atomic({}, remove_keys=present)
        for key in present:
            os.environ.pop(key, None)
        logger.info("Deleted custom environment keys: %s", sorted(present))

    def reload_env(self) -> dict[str, Any]:
        """Reload .env from disk into os.environ and the live settings singleton."""
        with self._lock:
            env_map = _parse_env_file(self.env_path)
            reloaded_keys: list[str] = []
            warnings: list[str] = []

            for key, raw_str in env_map.items():
                if not VALID_ENV_KEY_RE.match(key) or key in EXCLUDED_SETTINGS_FIELDS:
                    continue
                os.environ[key] = raw_str
                if key in Settings.model_fields:
                    try:
                        typed_val = self._coerce_to_settings_type(key, raw_str)
                        setattr(self.settings_obj, key, typed_val)
                        reloaded_keys.append(key)
                    except Exception as exc:
                        warnings.append(f"Skipped invalid value for {key} during reload: {exc}")
                else:
                    reloaded_keys.append(key)

                if key in {"OLLAMA_HOST", "OLLAMA_BASE_URL"} and raw_str:
                    host = (urlparse(raw_str.strip()).hostname or "").lower()
                    if host and host not in LOOPBACK_HOSTS:
                        warnings.append(
                            f"SECURITY WARNING: {key} points to non-loopback host '{host}'."
                        )

            self.refresh_provider_caches(reload_models=True)
            logger.info("Reloaded %d environment keys from .env", len(reloaded_keys))
            snapshot = self.get_snapshot()
            return {
                "reloaded_keys": sorted(reloaded_keys),
                "updated_keys": sorted(reloaded_keys),
                "reloaded": True,
                "requires_restart_keys": [],
                "warnings": warnings,
                "entries": snapshot["entries"],
                "snapshot": snapshot,
            }


_env_manager: EnvManager | None = None


def get_env_manager() -> EnvManager:
    global _env_manager
    if _env_manager is None:
        _env_manager = EnvManager()
    return _env_manager
