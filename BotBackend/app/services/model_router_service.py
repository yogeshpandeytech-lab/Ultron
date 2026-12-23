"""
Dynamic Multi-Model Priority & Fallback Chain Engine (ULT-103).

Manages ordered provider+model fallback chains across 6 capability pipelines:
- chat
- planner
- vision
- stt
- tts
- embeddings

Persists configuration atomically to BotBackend/data/model_routing.json,
auto-reloads on disk changes, syncs primary model settings to Settings/.env,
discovers local Ollama models + capabilities + configured cloud providers,
and runs lightweight connectivity probes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.config import settings
from app.core.sanitizer import mask_secrets
from app.providers.llm.openai_compatible import resolve_env_secret
from app.services.env_manager import EnvManager, get_env_manager, get_ollama_base_url

logger = logging.getLogger(__name__)

PIPELINES: tuple[str, ...] = (
    "chat",
    "planner",
    "vision",
    "stt",
    "tts",
    "embeddings",
)

def _canonical_provider(name: str) -> str:
    raw = (name or "").strip()
    lowered = raw.lower()
    if lowered in {"freellmmodels", "freellmapi", "free_llm_models"}:
        return "freeLLMModels"
    if lowered in {"qwen3-asr", "qwen_asr"}:
        return "qwen3_asr"
    return lowered


SUPPORTED_PROVIDERS: dict[str, list[str]] = {
    "chat": ["freeLLMModels", "ollama", "groq", "gemini", "openai", "openai_compatible", "dummy"],
    "planner": ["freeLLMModels", "ollama", "groq", "gemini", "openai", "openai_compatible", "dummy"],
    "vision": ["freeLLMModels", "ollama", "gemini", "groq", "openai", "openai_compatible"],
    "stt": ["qwen3_asr", "parakeet", "faster_whisper", "groq_whisper", "deepgram", "elevenlabs", "gemini"],
    "tts": ["supertonic", "qwen3_tts", "fish_speech", "kokoro", "edge_tts", "elevenlabs", "deepgram", "gemini"],
    "embeddings": ["bge_m3"],
}

ENV_VAR_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
RAW_SECRET_PREFIXES = ("sk-", "gsk_", "aiza", "ghp_", "dg_", "bearer ")


class ModelChainEntry(BaseModel):
    """Single prioritized model provider entry in a capability pipeline chain."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(default="", max_length=128)
    provider: str = Field(..., min_length=1, max_length=64)
    model: str = Field(..., min_length=1, max_length=256)
    label: str = Field(default="", max_length=256)
    enabled: bool = True
    is_local: bool | None = None
    local: bool | None = None
    timeout_seconds: float = Field(default=25.0, gt=0.0, le=600.0)
    base_url: str | None = None
    api_key_env: str | None = None
    capabilities: list[str] = Field(default_factory=list)

    @field_validator("provider", "model", mode="before")
    @classmethod
    def _strip_required(cls, v: Any) -> str:
        if not isinstance(v, str) or not v.strip():
            raise ValueError("Field must be a non-empty string.")
        return v.strip()

    @field_validator("id", "label", mode="before")
    @classmethod
    def _strip_optional_text(cls, v: Any) -> str:
        if v is None:
            return ""
        return str(v).strip()

    @field_validator("provider")
    @classmethod
    def _normalize_provider(cls, v: str) -> str:
        return _canonical_provider(v)

    @field_validator("timeout_seconds")
    @classmethod
    def _validate_finite_timeout(cls, v: float) -> float:
        if not math.isfinite(v) or v <= 0 or v > 600:
            raise ValueError("timeout_seconds must be a finite number between 0 and 600.")
        return float(v)

    @field_validator("base_url", mode="before")
    @classmethod
    def _validate_base_url(cls, v: Any) -> str | None:
        if v is None:
            return None
        text = str(v).strip()
        if not text:
            return None
        parsed = urlparse(text)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            raise ValueError("base_url must be a valid http:// or https:// URL.")
        return text.rstrip("/")

    @field_validator("api_key_env", mode="before")
    @classmethod
    def _validate_api_key_env(cls, v: Any) -> str | None:
        if v is None:
            return None
        text = str(v).strip()
        if not text:
            return None
        lowered = text.lower()
        if any(lowered.startswith(prefix) for prefix in RAW_SECRET_PREFIXES):
            raise ValueError("api_key_env must be an environment variable name, never a raw secret key.")
        if not ENV_VAR_NAME_RE.match(text):
            raise ValueError("api_key_env must be a valid environment variable name (e.g. OPENAI_API_KEY).")
        return text

    @model_validator(mode="after")
    def _validate_provider_requirements(self) -> "ModelChainEntry":
        if not self.id:
            self.id = f"{self.provider}-{self.model}"
        if not self.label:
            self.label = f"{self.provider}/{self.model}"
        if self.is_local is None:
            if self.local is not None:
                self.is_local = bool(self.local)
            else:
                self.is_local = self.provider in {"ollama", "faster_whisper", "kokoro", "supertonic", "bge_m3"}
        self.local = self.is_local
        if self.provider == "openai_compatible" and not self.base_url:
            raise ValueError("openai_compatible entries require a valid base_url.")
        return self


def _build_default_chains(cfg: Any | None = None) -> dict[str, list[ModelChainEntry]]:
    """Build sane local-first default chains reflecting active Settings."""
    c = cfg or settings
    ollama_timeout = float(getattr(c, "OLLAMA_TIMEOUT", 25.0) or 25.0)
    ollama_model = getattr(c, "OLLAMA_MODEL", "llama3.2") or "llama3.2"
    ollama_vision = getattr(c, "OLLAMA_VISION_MODEL", "moondream") or "moondream"
    groq_model = getattr(c, "GROQ_MODEL", "openai/gpt-oss-120b") or "openai/gpt-oss-120b"
    gemini_model = getattr(c, "GEMINI_MODEL", "gemini-3-flash-preview") or "gemini-3-flash-preview"
    gemini_fallback = getattr(c, "GEMINI_FALLBACK_MODEL_NAME", gemini_model) or gemini_model
    openai_model = getattr(c, "OPENAI_MODEL", "gpt-4o-mini") or "gpt-4o-mini"
    stt_model = getattr(c, "VOICE_STT_MODEL", "small") or "small"
    dg_model = getattr(c, "DEEPGRAM_MODEL", "nova-3") or "nova-3"
    dg_timeout = float(getattr(c, "DEEPGRAM_TIMEOUT_SECONDS", 30.0) or 30.0)
    emb_model = getattr(c, "EMBEDDING_MODEL_NAME", "BAAI/bge-m3") or "BAAI/bge-m3"

    return {
        "chat": [
            ModelChainEntry(
                id="chat-ollama-primary",
                provider="ollama",
                model=ollama_model,
                label=f"Local Ollama ({ollama_model})",
                enabled=True,
                is_local=True,
                timeout_seconds=ollama_timeout,
            ),
            ModelChainEntry(
                id="chat-groq-fallback",
                provider="groq",
                model=groq_model,
                label=f"Groq ({groq_model})",
                enabled=True,
                is_local=False,
                timeout_seconds=60.0,
                api_key_env="GROQ_API_KEY",
            ),
            ModelChainEntry(
                id="chat-gemini-fallback",
                provider="gemini",
                model=gemini_model,
                label=f"Gemini ({gemini_model})",
                enabled=True,
                is_local=False,
                timeout_seconds=60.0,
                api_key_env="GEMINI_API_KEY",
            ),
            ModelChainEntry(
                id="chat-openai-fallback",
                provider="openai",
                model=openai_model,
                label=f"OpenAI ({openai_model})",
                enabled=True,
                is_local=False,
                timeout_seconds=60.0,
                api_key_env="OPENAI_API_KEY",
            ),
        ],
        "planner": [
            ModelChainEntry(
                id="planner-ollama-primary",
                provider="ollama",
                model=ollama_model,
                label=f"Local Ollama ({ollama_model})",
                enabled=True,
                is_local=True,
                timeout_seconds=ollama_timeout,
            ),
            ModelChainEntry(
                id="planner-groq-fallback",
                provider="groq",
                model=groq_model,
                label=f"Groq ({groq_model})",
                enabled=True,
                is_local=False,
                timeout_seconds=40.0,
                api_key_env="GROQ_API_KEY",
            ),
            ModelChainEntry(
                id="planner-gemini-fallback",
                provider="gemini",
                model=gemini_fallback,
                label=f"Gemini ({gemini_fallback})",
                enabled=True,
                is_local=False,
                timeout_seconds=40.0,
                api_key_env="GEMINI_API_KEY",
            ),
            ModelChainEntry(
                id="planner-openai-fallback",
                provider="openai",
                model=openai_model,
                label=f"OpenAI ({openai_model})",
                enabled=True,
                is_local=False,
                timeout_seconds=60.0,
                api_key_env="OPENAI_API_KEY",
            ),
        ],
        "vision": [
            ModelChainEntry(
                id="vision-ollama-qwen3vl",
                provider="ollama",
                model="qwen3-vl:8b",
                label="Local Ollama Vision (qwen3-vl:8b)",
                enabled=True,
                is_local=True,
                timeout_seconds=90.0,
            ),
            ModelChainEntry(
                id="vision-ollama-moondream",
                provider="ollama",
                model=ollama_vision,
                label=f"Local Ollama Vision ({ollama_vision})",
                enabled=True,
                is_local=True,
                timeout_seconds=90.0,
            ),
            ModelChainEntry(
                id="vision-gemini-fallback",
                provider="gemini",
                model=gemini_fallback,
                label=f"Gemini Vision ({gemini_fallback})",
                enabled=True,
                is_local=False,
                timeout_seconds=60.0,
                api_key_env="GEMINI_API_KEY",
            ),
            ModelChainEntry(
                id="vision-groq-fallback",
                provider="groq",
                model="qwen/qwen3.8-27b",
                label="Groq Vision (qwen/qwen3.8-27b)",
                enabled=True,
                is_local=False,
                timeout_seconds=60.0,
                api_key_env="GROQ_API_KEY",
            ),
        ],
        "stt": [
            ModelChainEntry(
                id="stt-faster-whisper-local",
                provider="faster_whisper",
                model=stt_model,
                label=f"Local Faster-Whisper ({stt_model})",
                enabled=True,
                is_local=True,
                timeout_seconds=60.0,
            ),
            ModelChainEntry(
                id="stt-groq-whisper",
                provider="groq_whisper",
                model="whisper-large-v3-turbo",
                label="Groq Whisper (whisper-large-v3-turbo)",
                enabled=True,
                is_local=False,
                timeout_seconds=60.0,
                api_key_env="GROQ_API_KEY",
            ),
            ModelChainEntry(
                id="stt-deepgram",
                provider="deepgram",
                model=dg_model,
                label=f"Deepgram ({dg_model})",
                enabled=True,
                is_local=False,
                timeout_seconds=dg_timeout,
                api_key_env="DEEPGRAM_API_KEY",
            ),
        ],
        "tts": [
            ModelChainEntry(
                id="tts-kokoro-local",
                provider="kokoro",
                model="kokoro-82m",
                label="Local Kokoro-82M (CPU)",
                enabled=True,
                is_local=True,
                timeout_seconds=60.0,
            ),
            ModelChainEntry(
                id="tts-edge-tts",
                provider="edge_tts",
                model="en-IN-PrabhatNeural",
                label="Microsoft Edge-TTS (Cloud)",
                enabled=True,
                is_local=False,
                timeout_seconds=40.0,
            ),
        ],
        "embeddings": [
            ModelChainEntry(
                id="embeddings-bge-m3",
                provider="bge_m3",
                model=emb_model,
                label=f"Local BGE-M3 ({emb_model})",
                enabled=True,
                is_local=True,
                timeout_seconds=60.0,
            ),
        ],
    }


def _infer_ollama_capabilities(model_name: str, show_data: dict[str, Any] | None) -> dict[str, Any]:
    """Infer tools / vision / thinking capabilities from Ollama /api/show payload."""
    caps_list: list[str] = []
    tools = False
    vision = False
    thinking = False

    if isinstance(show_data, dict):
        raw_caps = show_data.get("capabilities")
        if isinstance(raw_caps, list):
            caps_list = [str(c).lower() for c in raw_caps]
            tools = "tools" in caps_list
            vision = "vision" in caps_list
            thinking = "thinking" in caps_list or "reasoning" in caps_list

        details = show_data.get("details") or {}
        families = [str(f).lower() for f in (details.get("families") or [])]
        family = str(details.get("family") or "").lower()
        all_fam = set(families + ([family] if family else []))
        if any(tag in f for f in all_fam for tag in ("clip", "mllama", "vl", "vision", "moondream", "llava")):
            vision = True

        model_info = show_data.get("model_info") or {}
        if isinstance(model_info, dict):
            if any("vision" in k.lower() or "mmproj" in k.lower() for k in model_info.keys()):
                vision = True

        template = str(show_data.get("template") or "")
        if ".Tools" in template or "tool_call" in template.lower():
            tools = True
        if "<think>" in template or "thinking" in template.lower():
            thinking = True

    lowered_name = model_name.lower()
    if any(tag in lowered_name for tag in ("vl", "moondream", "llava", "vision", "minicpm-v")):
        vision = True
    if any(tag in lowered_name for tag in ("deepseek-r1", "qwq", "thinking", "qwen3")):
        thinking = True

    return {
        "tools": tools,
        "vision": vision,
        "thinking": thinking,
        "raw": caps_list,
    }


class ModelRouterService:
    """Service managing ordered model chains, discovery, and probes."""

    def __init__(
        self,
        *,
        config_path: Path | None = None,
        env_manager: EnvManager | None = None,
        settings_obj: Any | None = None,
    ) -> None:
        cfg = settings_obj or settings
        backend_root = cfg.APP_DIR.parent
        self.config_path: Path = config_path or (backend_root / "data" / "model_routing.json")
        self._env_manager = env_manager
        self.settings_obj = cfg
        self._lock = RLock()
        self._chains: dict[str, list[ModelChainEntry]] | None = None
        self._loaded_mtime_ns: int | None = None
        self._updated_at: str | None = None

    def _get_env_manager(self) -> EnvManager:
        return self._env_manager or get_env_manager()

    def _load_unlocked(self) -> dict[str, list[ModelChainEntry]]:
        defaults = _build_default_chains(self.settings_obj)
        if not self.config_path.exists():
            self._chains = defaults
            self._loaded_mtime_ns = None
            self._updated_at = None
            return self._chains

        try:
            stat = self.config_path.stat()
            if self._chains is not None and self._loaded_mtime_ns == stat.st_mtime_ns:
                return self._chains
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Failed to load %s (%s); using defaults.", self.config_path, exc)
            self._chains = defaults
            self._loaded_mtime_ns = None
            return self._chains

        raw_chains = raw.get("chains", raw) if isinstance(raw, dict) else {}
        loaded: dict[str, list[ModelChainEntry]] = {}
        for pipeline in PIPELINES:
            entries_raw = raw_chains.get(pipeline)
            if isinstance(entries_raw, list) and entries_raw:
                parsed_entries: list[ModelChainEntry] = []
                for item in entries_raw:
                    try:
                        entry = ModelChainEntry.model_validate(item)
                        if entry.provider in SUPPORTED_PROVIDERS[pipeline]:
                            parsed_entries.append(entry)
                    except Exception as exc:
                        logger.warning("Skipping invalid entry in %s chain: %s", pipeline, exc)
                loaded[pipeline] = parsed_entries if parsed_entries else defaults[pipeline]
            else:
                loaded[pipeline] = defaults[pipeline]

        self._chains = loaded
        self._loaded_mtime_ns = stat.st_mtime_ns
        self._updated_at = raw.get("updated_at") if isinstance(raw, dict) else None
        return self._chains

    def reload(self) -> None:
        with self._lock:
            self._chains = None
            self._loaded_mtime_ns = None
            self._load_unlocked()

    def get_chain(self, pipeline: str, *, include_disabled: bool = False) -> list[ModelChainEntry]:
        """Return active ordered entries for one capability pipeline."""
        if pipeline not in PIPELINES:
            raise ValueError(f"Unsupported pipeline '{pipeline}'. Must be one of {PIPELINES}.")
        with self._lock:
            chains = self._load_unlocked()
            items = list(chains[pipeline])
            if not include_disabled:
                items = [entry for entry in items if entry.enabled]
            return items

    def get_config(self) -> dict[str, Any]:
        """Return all 6 ordered chains + supported providers metadata."""
        with self._lock:
            chains = self._load_unlocked()
            serialized_chains = {
                pipeline: [
                    {
                        **entry.model_dump(exclude={"local"}),
                        "is_local": bool(entry.is_local),
                        "local": bool(entry.is_local),
                        "priority": idx + 1,
                    }
                    for idx, entry in enumerate(chains[pipeline])
                ]
                for pipeline in PIPELINES
            }
            return {
                "config_path": str(self.config_path),
                "updated_at": self._updated_at,
                "chains": serialized_chains,
                "pipelines": serialized_chains,
                "supported_providers": SUPPORTED_PROVIDERS,
            }

    def _validate_pipeline_entries(self, pipeline: str, raw_entries: list[Any]) -> list[ModelChainEntry]:
        if pipeline not in PIPELINES:
            raise ValueError(f"Unsupported pipeline '{pipeline}'. Allowed: {', '.join(PIPELINES)}.")
        if not isinstance(raw_entries, list) or len(raw_entries) == 0:
            raise ValueError(f"Pipeline '{pipeline}' chain must contain at least 1 entry.")

        validated: list[ModelChainEntry] = []
        seen_ids: set[str] = set()
        allowed_providers = set(SUPPORTED_PROVIDERS[pipeline])

        for idx, item in enumerate(raw_entries):
            entry = ModelChainEntry.model_validate(item)
            if entry.provider not in allowed_providers:
                raise ValueError(
                    f"Provider '{entry.provider}' is not supported for pipeline '{pipeline}'. "
                    f"Allowed: {sorted(allowed_providers)}."
                )
            if entry.id in seen_ids:
                raise ValueError(f"Duplicate entry id '{entry.id}' in pipeline '{pipeline}'.")
            seen_ids.add(entry.id)
            validated.append(entry)

        if not any(e.enabled for e in validated):
            raise ValueError(f"Pipeline '{pipeline}' must have at least 1 enabled entry.")

        return validated

    def _write_config_atomic(self, payload: dict[str, Any]) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(payload, indent=2) + "\n"
        tmp = tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=self.config_path.parent,
            delete=False,
            prefix=".model_routing.tmp.",
        )
        try:
            tmp.write(serialized)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            os.replace(tmp.name, self.config_path)
        except Exception:
            try:
                tmp.close()
            except Exception:
                pass
            if os.path.exists(tmp.name):
                os.unlink(tmp.name)
            raise

    def _sync_primary_env_vars(self, chains: dict[str, list[ModelChainEntry]]) -> list[str]:
        """Sync primary enabled model vars back to Settings and .env where applicable."""
        updates: dict[str, Any] = {}

        chat_enabled = [e for e in chains["chat"] if e.enabled]
        if chat_enabled:
            primary_chat = chat_enabled[0]
            if primary_chat.provider in {"ollama", "groq", "gemini", "openai", "dummy"}:
                updates["LLM_PROVIDER"] = primary_chat.provider
            if primary_chat.provider == "ollama":
                updates["OLLAMA_MODEL"] = primary_chat.model
                updates["OLLAMA_TIMEOUT"] = primary_chat.timeout_seconds
            elif primary_chat.provider == "freeLLMModels":
                updates["FREE_LLM_MODELS_MODEL"] = primary_chat.model
                if primary_chat.base_url:
                    updates["FREE_LLM_MODELS_BASE_URL"] = primary_chat.base_url
            elif primary_chat.provider == "groq":
                updates["GROQ_MODEL"] = primary_chat.model
            elif primary_chat.provider == "gemini":
                updates["GEMINI_MODEL"] = primary_chat.model
            elif primary_chat.provider == "openai":
                updates["OPENAI_MODEL"] = primary_chat.model

        vision_enabled = [e for e in chains["vision"] if e.enabled]
        if vision_enabled:
            for v in vision_enabled:
                if v.provider == "ollama":
                    updates["OLLAMA_VISION_MODEL"] = v.model
                    break

        stt_enabled = [e for e in chains["stt"] if e.enabled]
        if stt_enabled:
            for s in stt_enabled:
                if s.provider == "qwen3_asr":
                    updates["QWEN_ASR_MODEL"] = s.model
                    if s.base_url:
                        updates["QWEN_ASR_BASE_URL"] = s.base_url
                    break
            for s in stt_enabled:
                if s.provider == "faster_whisper":
                    updates["VOICE_STT_MODEL"] = s.model
                    break
            for s in stt_enabled:
                if s.provider == "deepgram":
                    updates["DEEPGRAM_MODEL"] = s.model
                    break
            for s in stt_enabled:
                if s.provider == "elevenlabs":
                    updates["ELEVENLABS_STT_MODEL"] = s.model
                    break

        tts_enabled = [e for e in chains["tts"] if e.enabled]
        if tts_enabled:
            for t in tts_enabled:
                if t.provider == "elevenlabs":
                    updates["ELEVENLABS_TTS_MODEL"] = t.model
                    break
            for t in tts_enabled:
                if t.provider == "deepgram":
                    updates["DEEPGRAM_TTS_MODEL"] = t.model
                    break
            for t in tts_enabled:
                if t.provider == "gemini":
                    updates["GEMINI_TTS_MODEL"] = t.model
                    break

        emb_enabled = [e for e in chains["embeddings"] if e.enabled]
        if emb_enabled and emb_enabled[0].provider == "bge_m3":
            updates["EMBEDDING_MODEL_NAME"] = emb_enabled[0].model

        if not updates:
            return []

        mgr = self._get_env_manager()
        if mgr.env_path.exists():
            mgr.update_env(updates=updates, reload_models=False)
        else:
            for k, v in updates.items():
                os.environ[k] = str(v)
                if hasattr(self.settings_obj, k):
                    setattr(self.settings_obj, k, v)
        return sorted(updates.keys())

    def update_config(self, chains_payload: dict[str, list[Any]]) -> dict[str, Any]:
        """Validate, atomically persist, and sync updated routing chains."""
        if not isinstance(chains_payload, dict) or not chains_payload:
            raise ValueError("chains must be a non-empty mapping of pipeline names to ordered entries.")

        with self._lock:
            current = self._load_unlocked()
            merged: dict[str, list[ModelChainEntry]] = {
                p: list(current[p]) for p in PIPELINES
            }
            for pipeline, entries in chains_payload.items():
                merged[pipeline] = self._validate_pipeline_entries(pipeline, entries)

            now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
            persisted = {
                "version": 1,
                "updated_at": now_iso,
                "chains": {
                    p: [e.model_dump() for e in merged[p]]
                    for p in PIPELINES
                },
            }
            self._write_config_atomic(persisted)
            self._chains = merged
            self._updated_at = now_iso
            try:
                self._loaded_mtime_ns = self.config_path.stat().st_mtime_ns
            except OSError:
                self._loaded_mtime_ns = None

            synced_vars = self._sync_primary_env_vars(merged)
            logger.info("Updated model_routing.json pipelines=%s synced_env=%s", sorted(chains_payload.keys()), synced_vars)
            return {
                **self.get_config(),
                "synced_env_keys": synced_vars,
            }

    async def discover_models(self) -> dict[str, Any]:
        """Query local Ollama (/api/tags + /api/show, 5s timeout) and list configured cloud/local models."""
        ollama_url = get_ollama_base_url(self.settings_obj)
        ollama_info: dict[str, Any] = {
            "status": "offline",
            "base_url": ollama_url,
            "models": [],
            "error": None,
        }

        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                tags_resp = await client.get(f"{ollama_url}/api/tags")
                tags_resp.raise_for_status()
                tags_data = tags_resp.json()
                raw_models = tags_data.get("models") or []

                async def _inspect_one(item: dict[str, Any]) -> dict[str, Any]:
                    name = str(item.get("name") or item.get("model") or "").strip()
                    show_data: dict[str, Any] | None = None
                    if name:
                        try:
                            show_resp = await client.post(
                                f"{ollama_url}/api/show",
                                json={"model": name},
                            )
                            if show_resp.status_code == 200:
                                show_data = show_resp.json()
                        except Exception:
                            show_data = None
                    details = (show_data or {}).get("details") or item.get("details") or {}
                    caps = _infer_ollama_capabilities(name, show_data)
                    return {
                        "name": name,
                        "size_bytes": item.get("size", 0),
                        "modified_at": item.get("modified_at"),
                        "family": details.get("family"),
                        "parameter_size": details.get("parameter_size"),
                        "quantization_level": details.get("quantization_level"),
                        "capabilities": caps,
                    }

                inspected = await asyncio.gather(
                    *[_inspect_one(m) for m in raw_models if isinstance(m, dict)],
                    return_exceptions=False,
                )
                ollama_info = {
                    "status": "online",
                    "base_url": ollama_url,
                    "models": inspected,
                    "error": None,
                }
        except Exception as exc:
            sanitized_err, _ = mask_secrets(str(exc))
            ollama_info["error"] = sanitized_err[:200]

        groq_key = resolve_env_secret(None, "GROQ_API_KEY")
        gemini_key = resolve_env_secret(None, "GEMINI_API_KEY")
        openai_key = resolve_env_secret(None, "OPENAI_API_KEY")
        deepgram_key = resolve_env_secret(None, "DEEPGRAM_API_KEY")
        elevenlabs_key = resolve_env_secret(None, "ELEVENLABS_API_KEY")
        dashscope_key = resolve_env_secret(None, "DASHSCOPE_API_KEY")
        hf_token = resolve_env_secret(None, "HF_TOKEN")
        qwen_asr_base = (getattr(self.settings_obj, "QWEN_ASR_BASE_URL", "") or os.environ.get("QWEN_ASR_BASE_URL", "") or "").strip()
        free_base_url = (
            getattr(self.settings_obj, "FREE_LLM_MODELS_BASE_URL", "")
            or os.environ.get("FREE_LLM_MODELS_BASE_URL", "")
            or "http://127.0.0.1:31415/v1"
        ).strip().rstrip("/")
        if free_base_url and not free_base_url.endswith("/v1") and "/v1/" not in free_base_url:
            free_base_url = f"{free_base_url}/v1"
        free_key = resolve_env_secret(None, "FREE_LLM_MODELS_API_KEY")

        groq_configured = bool(groq_key and not groq_key.startswith("your_"))
        gemini_configured = bool(gemini_key and not gemini_key.startswith("your_"))
        openai_configured = bool(openai_key and not openai_key.startswith("your_"))
        deepgram_configured = bool(deepgram_key and not deepgram_key.startswith("your_"))
        elevenlabs_configured = bool(elevenlabs_key and not elevenlabs_key.startswith("your_"))
        qwen_asr_configured = bool(qwen_asr_base or (dashscope_key and not dashscope_key.startswith("your_")) or (hf_token and not hf_token.startswith("your_")))
        free_configured = bool(free_base_url and free_key and not free_key.startswith("your_"))

        # Live model catalog queries (short 4s timeout, safe curated fallback)
        live_groq_chat: list[str] = []
        live_groq_stt: list[str] = []
        live_gemini: list[str] = []
        live_dg_stt: list[str] = []
        live_dg_tts: list[str] = []
        live_el_tts: list[str] = []
        live_el_stt: list[str] = []
        live_free_models: list[str] = []
        free_gateway_online = False
        free_gateway_error: str | None = None

        async def _probe_live_catalogs() -> None:
            nonlocal free_gateway_online, free_gateway_error
            async with httpx.AsyncClient(timeout=4.0) as client:
                tasks: list[tuple[str, Any]] = []
                if groq_configured:
                    tasks.append(("groq", client.get("https://api.groq.com/openai/v1/models", headers={"Authorization": f"Bearer {groq_key}"})))
                if gemini_configured:
                    tasks.append(("gemini", client.get("https://generativelanguage.googleapis.com/v1beta/models", params={"key": gemini_key})))
                if deepgram_configured:
                    tasks.append(("deepgram", client.get("https://api.deepgram.com/v1/models", headers={"Authorization": f"Token {deepgram_key}"})))
                if elevenlabs_configured:
                    tasks.append(("elevenlabs", client.get("https://api.elevenlabs.io/v1/models", headers={"xi-api-key": elevenlabs_key})))
                if free_base_url:
                    free_hdrs = {"Authorization": f"Bearer {free_key}"} if free_key else {}
                    tasks.append(("freeLLMModels", client.get(f"{free_base_url}/models", headers=free_hdrs)))

                if not tasks:
                    return
                resps = await asyncio.gather(*(t[1] for t in tasks), return_exceptions=True)
                for (tag, _), resp in zip(tasks, resps):
                    if tag == "freeLLMModels":
                        if isinstance(resp, Exception):
                            free_gateway_error = str(resp)[:120]
                            continue
                        status_code = getattr(resp, "status_code", 0)
                        if status_code in {200, 401, 403}:
                            free_gateway_online = True
                        if status_code == 401:
                            free_gateway_error = "FreeLLMAPI gateway running — enter FREE_LLM_MODELS_API_KEY to unlock live models."
                            continue
                    if isinstance(resp, Exception) or getattr(resp, "status_code", 0) != 200:
                        continue
                    try:
                        body = resp.json()
                    except Exception:
                        continue
                    if tag == "freeLLMModels":
                        items = body.get("data") if isinstance(body, dict) else (body if isinstance(body, list) else [])
                        for m in items or []:
                            mid = str((m.get("id") if isinstance(m, dict) else m) or "").strip()
                            if mid and mid not in live_free_models:
                                live_free_models.append(mid)
                    elif tag == "groq":
                        for m in body.get("data") or []:
                            mid = str(m.get("id") or "").strip()
                            if not mid:
                                continue
                            if "whisper" in mid.lower():
                                live_groq_stt.append(mid)
                            elif "guard" not in mid.lower() and "tts" not in mid.lower():
                                live_groq_chat.append(mid)
                    elif tag == "gemini":
                        for m in body.get("models") or []:
                            name = str(m.get("name") or "").replace("models/", "").strip()
                            methods = m.get("supportedGenerationMethods") or []
                            if name and "gemini" in name.lower() and "generateContent" in methods:
                                live_gemini.append(name)
                    elif tag == "deepgram":
                        for m in body.get("stt") or []:
                            mid = str(m.get("canonical_name") or m.get("name") or "").strip()
                            if mid and mid not in live_dg_stt:
                                live_dg_stt.append(mid)
                        for m in body.get("tts") or []:
                            mid = str(m.get("canonical_name") or m.get("name") or "").strip()
                            if mid and mid not in live_dg_tts:
                                live_dg_tts.append(mid)
                    elif tag == "elevenlabs" and isinstance(body, list):
                        for m in body:
                            mid = str(m.get("model_id") or "").strip()
                            if not mid:
                                continue
                            if m.get("can_do_text_to_speech"):
                                live_el_tts.append(mid)
                        live_el_stt.extend(["scribe_v1", "scribe_v2"])

        try:
            await _probe_live_catalogs()
        except Exception:
            pass

        groq_chat_models = sorted({
            getattr(self.settings_obj, "GROQ_MODEL", "openai/gpt-oss-120b"),
            *(getattr(self.settings_obj, "MODEL_FALLBACK_CHAIN", []) or []),
            "openai/gpt-oss-120b",
            "openai/gpt-oss-20b",
            "qwen/qwen3.8-27b",
            *live_groq_chat,
        })
        groq_stt_models = sorted({
            "whisper-large-v3-turbo",
            "whisper-large-v3",
            "distil-whisper-large-v3-en",
            *live_groq_stt,
        })
        gemini_models = sorted({
            getattr(self.settings_obj, "GEMINI_MODEL", "gemini-3-flash-preview"),
            getattr(self.settings_obj, "GEMINI_FALLBACK_MODEL_NAME", "gemini-3-flash-preview"),
            "gemini-2.5-flash",
            "gemini-2.5-pro",
            *live_gemini[:15],
        })
        dg_stt_models = list(dict.fromkeys([
            getattr(self.settings_obj, "DEEPGRAM_MODEL", "nova-3"),
            "nova-3",
            "nova-2",
            "nova-2-general",
            "nova-2-meeting",
            "enhanced",
            "base",
            *live_dg_stt,
        ]))
        dg_tts_models = list(dict.fromkeys([
            getattr(self.settings_obj, "DEEPGRAM_TTS_MODEL", "aura-2-thalia-en"),
            "aura-2-thalia-en",
            "aura-2-apollo-en",
            "aura-asteria-en",
            "aura-luna-en",
            "aura-orion-en",
            "aura-zeus-en",
            *live_dg_tts,
        ]))
        el_tts_models = list(dict.fromkeys([
            getattr(self.settings_obj, "ELEVENLABS_TTS_MODEL", "eleven_multilingual_v2"),
            "eleven_multilingual_v2",
            "eleven_flash_v2_5",
            "eleven_turbo_v2_5",
            "eleven_monolingual_v1",
            *live_el_tts,
        ]))
        el_stt_models = list(dict.fromkeys([
            getattr(self.settings_obj, "ELEVENLABS_STT_MODEL", "scribe_v1"),
            "scribe_v1",
            "scribe_v2",
            *live_el_stt,
        ]))

        gemini_tts_models = list(dict.fromkeys([
            getattr(self.settings_obj, "GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts"),
            "gemini-2.5-flash-preview-tts",
            "gemini-2.5-pro-preview-tts",
            *[m for m in live_gemini if "tts" in m.lower()],
        ]))
        gemini_stt_models = list(dict.fromkeys([
            "gemini-2.5-flash",
            getattr(self.settings_obj, "GEMINI_MODEL", "gemini-3-flash-preview"),
            "gemini-2.5-pro",
            *[m for m in live_gemini[:10] if "tts" not in m.lower()],
        ]))
        qwen_asr_models = list(dict.fromkeys([
            getattr(self.settings_obj, "QWEN_ASR_MODEL", "Qwen/Qwen3-ASR-1.7B"),
            "Qwen/Qwen3-ASR-1.7B",
            "Qwen/Qwen3-ASR-0.6B",
            "qwen3-asr-flash",
            "qwen3-asr-flash-realtime",
        ]))
        free_llm_models_catalog = list(dict.fromkeys([
            *live_free_models,
            getattr(self.settings_obj, "FREE_LLM_MODELS_MODEL", "auto"),
            "auto",
        ]))

        cloud_providers = {
            "freeLLMModels": {
                "is_configured": free_configured,
                "gateway_online": free_gateway_online,
                "base_url": free_base_url,
                "api_key_env": "FREE_LLM_MODELS_API_KEY",
                "error": free_gateway_error,
                "models": {
                    "chat": free_llm_models_catalog,
                    "planner": free_llm_models_catalog,
                    "vision": free_llm_models_catalog,
                },
            },
            "groq": {
                "is_configured": groq_configured,
                "api_key_env": "GROQ_API_KEY",
                "models": {
                    "chat": groq_chat_models,
                    "planner": groq_chat_models,
                    "vision": ["qwen/qwen3.8-27b", "meta-llama/llama-4-scout-17b-16e-instruct"],
                    "stt": groq_stt_models,
                },
            },
            "groq_whisper": {
                "is_configured": groq_configured,
                "api_key_env": "GROQ_API_KEY",
                "models": {
                    "stt": groq_stt_models,
                },
            },
            "gemini": {
                "is_configured": gemini_configured,
                "api_key_env": "GEMINI_API_KEY",
                "models": {
                    "chat": gemini_models,
                    "planner": gemini_models,
                    "vision": gemini_models,
                    "stt": gemini_stt_models,
                    "tts": gemini_tts_models,
                },
            },
            "qwen3_asr": {
                "is_configured": qwen_asr_configured,
                "api_key_env": "DASHSCOPE_API_KEY",
                "base_url": qwen_asr_base or None,
                "models": {
                    "stt": qwen_asr_models,
                },
            },
            "parakeet": {
                "is_configured": bool(resolve_env_secret(None, "HF_TOKEN") or getattr(self.settings_obj, "PARAKEET_BASE_URL", "")),
                "api_key_env": "HF_TOKEN",
                "base_url": getattr(self.settings_obj, "PARAKEET_BASE_URL", "") or None,
                "models": {
                    "stt": ["nvidia/parakeet-tdt-0.6b-v3", "nvidia/parakeet-tdt-0.6b-v2"],
                },
            },
            "qwen3_tts": {
                "is_configured": bool((dashscope_key and not dashscope_key.startswith("your_")) or getattr(self.settings_obj, "QWEN_TTS_BASE_URL", "")),
                "api_key_env": "DASHSCOPE_API_KEY",
                "base_url": getattr(self.settings_obj, "QWEN_TTS_BASE_URL", "") or None,
                "models": {
                    "tts": ["Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice", "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice", "qwen3-tts-flash"],
                },
            },
            "fish_speech": {
                "is_configured": bool(resolve_env_secret(None, "FISH_AUDIO_API_KEY") or getattr(self.settings_obj, "FISH_SPEECH_BASE_URL", "")),
                "api_key_env": "FISH_AUDIO_API_KEY",
                "base_url": getattr(self.settings_obj, "FISH_SPEECH_BASE_URL", "") or None,
                "models": {
                    "tts": ["fish-speech-1.5", "openaudio-s1"],
                },
            },
            "openai": {
                "is_configured": openai_configured,
                "api_key_env": "OPENAI_API_KEY",
                "models": {
                    "chat": sorted({getattr(self.settings_obj, "OPENAI_MODEL", "gpt-4o-mini"), "gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"}),
                    "planner": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
                    "vision": ["gpt-4o-mini", "gpt-4o"],
                },
            },
            "deepgram": {
                "is_configured": deepgram_configured,
                "api_key_env": "DEEPGRAM_API_KEY",
                "models": {
                    "stt": dg_stt_models,
                    "tts": dg_tts_models,
                },
            },
            "elevenlabs": {
                "is_configured": elevenlabs_configured,
                "api_key_env": "ELEVENLABS_API_KEY",
                "models": {
                    "stt": el_stt_models,
                    "tts": el_tts_models,
                },
            },
            "supertonic": {
                "is_configured": True,
                "is_local": True,
                "models": {
                    "tts": [
                        "supertonic-3",
                        "supertonic-3/M1",
                        "supertonic-3/F1",
                        "supertonic-3/M2",
                        "supertonic-3/F2",
                        "supertonic-3/M3",
                        "supertonic-3/F3",
                    ],
                },
            },
            "kokoro": {
                "is_configured": True,
                "is_local": True,
                "models": {
                    "tts": ["kokoro-82m"],
                },
                "voices": {
                    "en": getattr(self.settings_obj, "VOICE_TTS_ENGLISH_VOICE", "am_michael"),
                    "hi": getattr(self.settings_obj, "VOICE_TTS_HINDI_VOICE", "hm_omega"),
                },
            },
            "edge_tts": {
                "is_configured": True,
                "is_local": False,
                "models": {
                    "tts": ["en-IN-PrabhatNeural", "hi-IN-MadhurNeural", "en-US-JennyNeural", "hi-IN-SwaraNeural", "en-IN-NeerjaNeural", "en-US-GuyNeural", "en-GB-SoniaNeural"],
                },
            },
            "faster_whisper": {
                "is_configured": True,
                "is_local": True,
                "models": {
                    "stt": list(dict.fromkeys([getattr(self.settings_obj, "VOICE_STT_MODEL", "small"), "tiny", "base", "small", "medium", "large-v3", "large-v3-turbo"])),
                },
            },
            "bge_m3": {
                "is_configured": True,
                "is_local": True,
                "models": {
                    "embeddings": [getattr(self.settings_obj, "EMBEDDING_MODEL_NAME", "BAAI/bge-m3")],
                },
            },
        }

        flat_discovered_models: list[dict[str, Any]] = []
        for m in ollama_info.get("models", []):
            caps_obj = m.get("capabilities") or {}
            caps_list = [k for k in ("tools", "vision", "thinking") if caps_obj.get(k)]
            for raw_cap in caps_obj.get("raw") or []:
                if raw_cap not in caps_list:
                    caps_list.append(raw_cap)
            flat_discovered_models.append({
                "name": m["name"],
                "provider": "ollama",
                "size": m.get("size_bytes", 0),
                "family": m.get("family"),
                "parameter_size": m.get("parameter_size"),
                "modified_at": m.get("modified_at"),
                "capabilities": caps_list,
                "supports_tools": bool(caps_obj.get("tools")),
                "supports_vision": bool(caps_obj.get("vision")),
                "supports_thinking": bool(caps_obj.get("thinking")),
            })

        return {
            "ollama": ollama_info,
            "reachable": ollama_info["status"] == "online",
            "host": ollama_info["base_url"],
            "models": flat_discovered_models,
            "error": ollama_info.get("error"),
            "cloud_providers": cloud_providers,
            "supported_providers": SUPPORTED_PROVIDERS,
        }

    async def test_model(
        self,
        *,
        pipeline: str = "chat",
        provider: str,
        model: str,
        base_url: str | None = None,
        api_key_env: str | None = None,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Execute a lightweight probe against a specific provider/model entry."""
        if pipeline not in PIPELINES:
            raise ValueError(f"Unsupported pipeline '{pipeline}'.")
        norm_provider = _canonical_provider(provider)
        if norm_provider not in SUPPORTED_PROVIDERS[pipeline]:
            raise ValueError(f"Provider '{norm_provider}' is not supported for pipeline '{pipeline}'.")
        # Validate base_url / api_key_env using entry validator
        validated = ModelChainEntry(
            id="probe",
            provider=norm_provider,
            model=model,
            label="probe",
            timeout_seconds=float(timeout_seconds or 12.0),
            base_url=base_url,
            api_key_env=api_key_env,
        )

        start = time.perf_counter()
        try:
            detail = await asyncio.wait_for(
                self._run_probe(pipeline=pipeline, entry=validated),
                timeout=float(timeout_seconds or 12.0),
            )
            latency_ms = round((time.perf_counter() - start) * 1000)
            return {
                "ok": True,
                "pipeline": pipeline,
                "provider": norm_provider,
                "model": validated.model,
                "latency_ms": latency_ms,
                "error": None,
                "detail": detail,
                "reply_preview": detail,
            }
        except Exception as exc:
            latency_ms = round((time.perf_counter() - start) * 1000)
            sanitized_err, _ = mask_secrets(str(exc))
            return {
                "ok": False,
                "pipeline": pipeline,
                "provider": norm_provider,
                "model": validated.model,
                "latency_ms": latency_ms,
                "error": sanitized_err[:240],
                "detail": None,
            }

    async def _run_probe(self, *, pipeline: str, entry: ModelChainEntry) -> str:
        from app.providers.llm.factory import LLMFactory
        from app.providers.llm.gemini_query_provider import GeminiQueryProvider

        if entry.provider == "ollama":
            host = (entry.base_url or get_ollama_base_url(self.settings_obj)).rstrip("/")
            if pipeline == "vision":
                async with httpx.AsyncClient(timeout=8.0) as client:
                    r = await client.post(f"{host}/api/show", json={"model": entry.model})
                    if r.status_code != 200:
                        raise RuntimeError(f"Ollama model '{entry.model}' unavailable ({r.status_code})")
                return f"Ollama vision model '{entry.model}' available"
            llm = LLMFactory.create_provider("ollama", model=entry.model, base_url=host, timeout=10.0)
            reply = await llm.chat(messages=[{"role": "user", "content": "Reply with OK"}], max_tokens=5)
            return f"Responded ({len(reply.text or '')} chars)"

        if entry.provider == "groq":
            llm = LLMFactory.create_provider("groq", model=entry.model, api_key_env=entry.api_key_env, timeout=10.0)
            reply = await llm.chat(messages=[{"role": "user", "content": "Reply with OK"}], max_tokens=5)
            return f"Responded ({len(reply.text or '')} chars)"

        if entry.provider == "gemini":
            if pipeline == "stt":
                from app.providers.speech.gemini_voice_provider import GeminiVoiceProvider
                key = GeminiVoiceProvider(api_key_env=entry.api_key_env, stt_model=entry.model)._resolve_key()
                return f"Gemini STT ready (model={entry.model}, key={len(key)} chars)"
            if pipeline == "tts":
                from app.providers.speech.gemini_voice_provider import GeminiVoiceProvider
                gv = GeminiVoiceProvider(api_key_env=entry.api_key_env, tts_model=entry.model)
                audio = await gv.generate_speech("Ultron voice ready.")
                return f"Gemini TTS synthesized {len(audio)} bytes"
            g = GeminiQueryProvider(model_name=entry.model, timeout=10.0, api_key_env=entry.api_key_env)
            reply = await g.generate(system_prompt="Reply OK.", user_prompt="Ping")
            return f"Responded ({len(reply.text or '')} chars)"

        if entry.provider in {"openai", "openai_compatible", "freeLLMModels"}:
            llm = LLMFactory.create_provider(
                entry.provider,
                model=entry.model,
                base_url=entry.base_url,
                api_key_env=entry.api_key_env,
                timeout=10.0,
            )
            reply = await llm.chat(messages=[{"role": "user", "content": "Reply with OK"}], max_tokens=5)
            return f"Responded ({len(reply.text or '')} chars)"

        if entry.provider == "qwen3_asr":
            from app.providers.speech.qwen_asr_provider import Qwen3ASRProvider
            qwen = Qwen3ASRProvider(model=entry.model, base_url=entry.base_url, api_key_env=entry.api_key_env)
            if qwen.base_url:
                return f"Qwen3-ASR endpoint configured ({qwen.base_url}, model={entry.model})"
            if qwen._resolve_dashscope_key():
                return f"Qwen3-ASR DashScope key ready (model={entry.model})"
            if qwen._resolve_hf_key():
                return f"Qwen3-ASR HF Router token ready (model={entry.model})"
            import importlib
            importlib.import_module("qwen_asr")
            return f"Qwen3-ASR local runtime ready ({entry.model})"

        if entry.provider == "parakeet":
            from app.providers.speech.parakeet_stt_provider import ParakeetSTTProvider
            pk = ParakeetSTTProvider(model=entry.model, base_url=entry.base_url, api_key_env=entry.api_key_env)
            if pk.base_url:
                return f"Parakeet TDT server ready ({pk.base_url})"
            if pk._resolve_key():
                return f"Parakeet TDT HF token active ({entry.model})"
            raise RuntimeError("Set HF_TOKEN or PARAKEET_BASE_URL for Parakeet TDT")

        if entry.provider == "qwen3_tts":
            from app.providers.speech.qwen_tts_provider import Qwen3TTSProvider
            qt = Qwen3TTSProvider(model=entry.model, base_url=entry.base_url, api_key_env=entry.api_key_env)
            if qt.base_url:
                return f"Qwen3-TTS server ready ({qt.base_url})"
            if qt._resolve_dashscope_key():
                return f"Qwen3-TTS DashScope active ({entry.model})"
            import importlib
            importlib.import_module("qwen_tts")
            return f"Qwen3-TTS local package ready ({entry.model})"

        if entry.provider == "fish_speech":
            from app.providers.speech.fish_speech_provider import FishSpeechTTSProvider
            fs = FishSpeechTTSProvider(model=entry.model, base_url=entry.base_url, api_key_env=entry.api_key_env)
            if fs.base_url:
                return f"Fish Speech server ready ({fs.base_url})"
            if fs._resolve_key():
                return f"Fish Audio API key active ({entry.model})"
            raise RuntimeError("Set FISH_AUDIO_API_KEY or FISH_SPEECH_BASE_URL for Fish Speech TTS")

        if entry.provider == "dummy":
            llm = LLMFactory.create_provider("dummy")
            reply = await llm.chat(messages=[{"role": "user", "content": "Ping"}], max_tokens=5)
            return f"Dummy OK ({reply.model})"

        if entry.provider == "faster_whisper":
            import importlib
            importlib.import_module("faster_whisper")
            return f"faster-whisper installed (model={entry.model})"

        if entry.provider == "groq_whisper":
            key = resolve_env_secret(entry.api_key_env, "GROQ_API_KEY")
            if not key:
                raise RuntimeError(f"{entry.api_key_env or 'GROQ_API_KEY'} not set")
            async with httpx.AsyncClient(timeout=8.0) as client:
                r = await client.get(
                    "https://api.groq.com/openai/v1/models",
                    headers={"Authorization": f"Bearer {key}"},
                )
                r.raise_for_status()
            return "Groq API key verified"

        if entry.provider == "deepgram":
            key = resolve_env_secret(entry.api_key_env, "DEEPGRAM_API_KEY")
            if not key:
                raise RuntimeError(f"{entry.api_key_env or 'DEEPGRAM_API_KEY'} not set")
            async with httpx.AsyncClient(timeout=8.0) as client:
                r = await client.get(
                    "https://api.deepgram.com/v1/projects",
                    headers={"Authorization": f"Token {key}"},
                )
                r.raise_for_status()
            return f"Deepgram API key verified ({pipeline.upper()} model={entry.model})"

        if entry.provider == "elevenlabs":
            key = resolve_env_secret(entry.api_key_env, "ELEVENLABS_API_KEY")
            if not key:
                raise RuntimeError(f"{entry.api_key_env or 'ELEVENLABS_API_KEY'} not set")
            async with httpx.AsyncClient(timeout=8.0) as client:
                r = await client.get(
                    "https://api.elevenlabs.io/v1/user",
                    headers={"xi-api-key": key},
                )
                r.raise_for_status()
            return f"ElevenLabs API key verified ({pipeline.upper()} model={entry.model})"

        if entry.provider == "supertonic":
            import importlib
            importlib.import_module("supertonic")
            return f"supertonic SDK installed (model={entry.model})"

        if entry.provider == "kokoro":
            import importlib
            importlib.import_module("kokoro")
            return "kokoro package installed"

        if entry.provider == "edge_tts":
            import importlib
            importlib.import_module("edge_tts")
            return "edge_tts package installed"

        if entry.provider == "bge_m3":
            from app.core.embedding_model import get_embedder
            embedder = await asyncio.to_thread(get_embedder)
            return f"Embedder ready ({type(embedder).__name__})"

        raise ValueError(f"No probe implemented for provider '{entry.provider}'.")


_model_router_service: ModelRouterService | None = None


def get_model_router_service() -> ModelRouterService:
    global _model_router_service
    if _model_router_service is None:
        _model_router_service = ModelRouterService()
    return _model_router_service
