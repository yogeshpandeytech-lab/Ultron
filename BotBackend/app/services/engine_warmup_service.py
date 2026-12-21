"""Sequential Startup Engine Warmup Service & Live Pipeline Telemetry."""

from __future__ import annotations

import asyncio
import copy
import importlib
import logging
import os
import time
from datetime import datetime, timezone
from threading import RLock
from typing import Any

import httpx

from app.config import settings
from app.providers.llm.openai_compatible import resolve_env_secret
from app.services.env_manager import get_ollama_base_url
from app.services.model_router_service import get_model_router_service

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class EngineWarmupService:
    """
    Sequentially initializes and warms up all ULTRON engines (Vector DB, BGE-M3,
    Reranker, Safety, STT, TTS, LLM & Vision) one by one at startup so the first
    user turn never stalls and the Dashboard can render live stage-by-stage progress.
    """

    def __init__(self) -> None:
        self._lock = RLock()
        self._task: asyncio.Task | None = None
        self._state: dict[str, Any] = {
            "status": "idle",  # idle | warming | ready | degraded
            "started_at": None,
            "finished_at": None,
            "current_engine_id": None,
            "progress_pct": 0,
            "engines": [],
        }

    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            snap = copy.deepcopy(self._state)
        engines = snap.get("engines", [])
        counts = {"total": len(engines), "ready": 0, "warming": 0, "pending": 0, "skipped": 0, "failed": 0}
        for eng in engines:
            st = eng.get("status", "pending")
            if st in counts:
                counts[st] += 1
            elif st == "degraded":
                counts["failed"] += 1
        snap["summary"] = counts
        return snap

    async def _broadcast_update(self) -> None:
        try:
            from app.api.v1.nexus import websocket_manager

            payload = {"type": "nexus.engines.warmup", "warmup": self.get_snapshot()}
            for conn in list(websocket_manager._connections.values()):
                if getattr(conn, "channel", None) == "nexus":
                    try:
                        await websocket_manager.send_json(conn, payload)
                    except Exception:
                        pass
        except Exception:
            # No active websocket or circular import at earliest startup tick is non-fatal
            pass

    def _build_stage_plan(self) -> list[dict[str, Any]]:
        stages: list[dict[str, Any]] = [
            {
                "id": "infra-qdrant",
                "stage": "infra",
                "title": "Qdrant Matrix",
                "provider": "qdrant",
                "model": settings.QDRANT_COLLECTION_NAME,
                "is_local": True,
                "status": "pending",
                "latency_ms": None,
                "detail": "Queued",
                "kind": "_qdrant",
            },
            {
                "id": "rag-embedder",
                "stage": "rag",
                "title": "BGE-M3 Embeddings",
                "provider": "bge_m3",
                "model": getattr(settings, "EMBEDDING_MODEL_NAME", "BAAI/bge-m3"),
                "is_local": True,
                "status": "pending",
                "latency_ms": None,
                "detail": "Queued",
                "kind": "_embedder",
            },
            {
                "id": "rag-reranker",
                "stage": "rag",
                "title": "Neural Reranker",
                "provider": "reranker",
                "model": getattr(settings, "RERANKER_MODEL_NAME", "BAAI/bge-reranker"),
                "is_local": True,
                "status": "pending",
                "latency_ms": None,
                "detail": "Queued",
                "kind": "_reranker",
            },
            {
                "id": "safety-guard",
                "stage": "safety",
                "title": "Emotion & Safety Guard",
                "provider": "detoxify",
                "model": getattr(settings, "EMOTION_MODEL", "roberta-emotion"),
                "is_local": True,
                "status": "pending",
                "latency_ms": None,
                "detail": "Queued",
                "kind": "_safety",
            },
        ]

        router = get_model_router_service()

        for entry in router.get_chain("stt"):
            stages.append({
                "id": f"stt-{entry.id}",
                "stage": "stt",
                "title": entry.label or f"{entry.provider}/{entry.model}",
                "provider": entry.provider,
                "model": entry.model,
                "is_local": bool(entry.is_local),
                "status": "pending",
                "latency_ms": None,
                "detail": "Queued",
                "kind": "_stt",
                "_entry": entry,
            })

        for entry in router.get_chain("tts"):
            stages.append({
                "id": f"tts-{entry.id}",
                "stage": "tts",
                "title": entry.label or f"{entry.provider}/{entry.model}",
                "provider": entry.provider,
                "model": entry.model,
                "is_local": bool(entry.is_local),
                "status": "pending",
                "latency_ms": None,
                "detail": "Queued",
                "kind": "_tts",
                "_entry": entry,
            })

        seen_llm: set[tuple[str, str]] = set()
        for pipe in ("chat", "planner", "vision"):
            for entry in router.get_chain(pipe):
                key = (entry.provider, entry.model)
                if key in seen_llm:
                    continue
                seen_llm.add(key)
                stages.append({
                    "id": f"{pipe}-{entry.id}",
                    "stage": "vision" if pipe == "vision" else "llm",
                    "title": entry.label or f"{entry.provider}/{entry.model}",
                    "provider": entry.provider,
                    "model": entry.model,
                    "is_local": bool(entry.is_local),
                    "status": "pending",
                    "latency_ms": None,
                    "detail": "Queued",
                    "kind": "_llm",
                    "_pipe": pipe,
                    "_entry": entry,
                })

        return stages

    @staticmethod
    def _public_stage(stage: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in stage.items() if not k.startswith("_") and k != "kind"}

    async def _run_stage(self, stage: dict[str, Any]) -> tuple[str, str]:
        kind = stage["kind"]

        if kind == "_qdrant":
            from app.providers.vectorstores.qdrant_store import QdrantStore
            store = QdrantStore()
            await store.ensure_collection()
            return "ready", f"Collection '{store.collection_name}' ready"

        if kind == "_embedder":
            from app.core.embedding_model import get_embedder
            emb = await asyncio.to_thread(get_embedder)
            return "ready", f"Loaded {type(emb).__name__}"

        if kind == "_reranker":
            from app.core.reranker_model import get_reranker
            rr = await asyncio.to_thread(get_reranker)
            return "ready", f"Loaded {type(rr).__name__}"

        if kind == "_safety":
            from app.providers.classifiers.abuse_detection import get_detoxify_model
            await asyncio.to_thread(get_detoxify_model)
            return "ready", "Emotion & toxicity models warm"

        entry = stage["_entry"]

        if kind == "_stt":
            if entry.provider == "faster_whisper":
                from app.providers.speech.local_whisper_provider import LocalWhisperSTTProvider
                lw = LocalWhisperSTTProvider(
                    model_size=entry.model or getattr(settings, "VOICE_STT_MODEL", "small"),
                    device=getattr(settings, "VOICE_STT_DEVICE", "cpu"),
                    compute_type=getattr(settings, "VOICE_STT_COMPUTE_TYPE", "int8"),
                )
                await asyncio.to_thread(lw._load_model)
                from app.providers.speech import local_whisper_provider

                loaded = (local_whisper_provider._loaded or ((lw.model_size,),))[0][0]
                if loaded != lw.model_size:
                    return "ready", f"Whisper '{lw.model_size}' is not downloaded; using '{loaded}'"
                return "ready", f"Whisper '{lw.model_size}' loaded in RAM"
            if entry.provider == "qwen3_asr":
                from app.providers.speech.qwen_asr_provider import Qwen3ASRProvider
                qw = Qwen3ASRProvider(model=entry.model, base_url=entry.base_url, api_key_env=entry.api_key_env)
                if qw.base_url:
                    return "ready", f"Custom Qwen3-ASR endpoint configured"
                if qw._resolve_dashscope_key():
                    return "ready", "DashScope Qwen3-ASR key active"
                if qw._resolve_hf_key():
                    return "ready", "HuggingFace Qwen3-ASR token active"
                try:
                    importlib.import_module("qwen_asr")
                    return "ready", "Local qwen-asr runtime available"
                except ImportError:
                    return "skipped", "Set DASHSCOPE_API_KEY, HF_TOKEN, or QWEN_ASR_BASE_URL"
            if entry.provider == "groq_whisper":
                key = resolve_env_secret(entry.api_key_env, "GROQ_API_KEY")
                return ("ready", "Groq Whisper API key configured") if key else ("skipped", "GROQ_API_KEY not set")
            if entry.provider == "deepgram":
                key = resolve_env_secret(entry.api_key_env, "DEEPGRAM_API_KEY")
                return ("ready", f"Deepgram STT ({entry.model}) ready") if key else ("skipped", "DEEPGRAM_API_KEY not set")
            if entry.provider == "elevenlabs":
                key = resolve_env_secret(entry.api_key_env, "ELEVENLABS_API_KEY")
                return ("ready", f"ElevenLabs Scribe ({entry.model}) ready") if key else ("skipped", "ELEVENLABS_API_KEY not set")
            if entry.provider == "gemini":
                key = resolve_env_secret(entry.api_key_env, "GEMINI_API_KEY")
                return ("ready", f"Gemini Audio STT ({entry.model}) ready") if key else ("skipped", "GEMINI_API_KEY not set")
            if entry.provider == "parakeet":
                has_parakeet = bool(getattr(settings, "PARAKEET_BASE_URL", "") or resolve_env_secret(entry.api_key_env, "HF_TOKEN"))
                return ("ready", f"Parakeet TDT ({entry.model}) ready") if has_parakeet else ("skipped", "Set HF_TOKEN or PARAKEET_BASE_URL")
            return "skipped", "Unknown STT provider"

        if kind == "_tts":
            if entry.provider == "supertonic":
                from app.providers.speech.supertonic_tts_provider import get_supertonic_provider
                st = get_supertonic_provider(entry.model or "supertonic-3")
                try:
                    msg = await asyncio.to_thread(st.warm_up)
                    return "ready", msg
                except Exception as exc:
                    return "skipped", f"Supertonic-3 warmup deferred: {str(exc)[:100]}"
            if entry.provider == "kokoro":
                from app.providers.speech.tts_kokoro_provider import KokoroTTSProvider
                kok = KokoroTTSProvider()
                try:
                    await asyncio.to_thread(kok._get_pipeline, "a")
                    return "ready", "Kokoro-82M pipeline loaded in RAM"
                except Exception as exc:
                    msg = str(exc) or type(exc).__name__
                    if "en_core_web_sm" in msg:
                        return "skipped", "en_core_web_sm missing — Edge-TTS / Cloud TTS active"
                    raise
            if entry.provider == "edge_tts":
                importlib.import_module("edge_tts")
                return "ready", f"Edge-TTS ({entry.model}) ready"
            if entry.provider == "elevenlabs":
                key = resolve_env_secret(entry.api_key_env, "ELEVENLABS_API_KEY")
                return ("ready", f"ElevenLabs TTS ({entry.model}) ready") if key else ("skipped", "ELEVENLABS_API_KEY not set")
            if entry.provider == "deepgram":
                key = resolve_env_secret(entry.api_key_env, "DEEPGRAM_API_KEY")
                return ("ready", f"Deepgram Aura ({entry.model}) ready") if key else ("skipped", "DEEPGRAM_API_KEY not set")
            if entry.provider == "gemini":
                key = resolve_env_secret(entry.api_key_env, "GEMINI_API_KEY")
                return ("ready", f"Gemini TTS ({entry.model}) ready") if key else ("skipped", "GEMINI_API_KEY not set")
            if entry.provider == "qwen3_tts":
                has_qwen_tts = bool(getattr(settings, "QWEN_TTS_BASE_URL", "") or resolve_env_secret(entry.api_key_env, "DASHSCOPE_API_KEY"))
                return ("ready", f"Qwen3-TTS ({entry.model}) ready") if has_qwen_tts else ("skipped", "Set DASHSCOPE_API_KEY or QWEN_TTS_BASE_URL")
            if entry.provider == "fish_speech":
                has_fish = bool(getattr(settings, "FISH_SPEECH_BASE_URL", "") or resolve_env_secret(entry.api_key_env, "FISH_AUDIO_API_KEY"))
                return ("ready", f"Fish Speech ({entry.model}) ready") if has_fish else ("skipped", "Set FISH_AUDIO_API_KEY or FISH_SPEECH_BASE_URL")
            return "skipped", "Unknown TTS provider"

        if kind == "_llm":
            if entry.provider == "dummy":
                return "ready", "Fallback responder ready"
            if entry.provider == "ollama":
                host = (entry.base_url or get_ollama_base_url(settings)).rstrip("/")
                try:
                    async with httpx.AsyncClient(timeout=2.5) as client:
                        resp = await client.get(f"{host}/api/tags")
                        resp.raise_for_status()
                        names = [str(m.get("name") or "") for m in (resp.json().get("models") or [])]
                        if entry.model not in names and f"{entry.model}:latest" not in names:
                            return "skipped", f"Model '{entry.model}' not pulled in Ollama"
                    if stage.get("_pipe") == "chat" and "-vl" in entry.model.lower():
                        # A picture model is too big to keep warm on a CPU-only PC: its abandoned warm-up kept
                        # half the CPU and 8.5 GB of memory busy. It loads when a task needs it.
                        return "ready", f"Ollama '{entry.model}' loads when needed"
                    if stage.get("_pipe") == "chat":
                        from app.providers.llm.ollama import OllamaLLM
                        from app.prompts.nexus_control import NEXUS_CONTROL_SYSTEM_PROMPT
                        llm = OllamaLLM(model=entry.model, host=host, timeout=15.0)
                        await llm.chat(
                            messages=[
                                {"role": "system", "content": NEXUS_CONTROL_SYSTEM_PROMPT},
                                {"role": "user", "content": "ping"},
                            ],
                            max_tokens=4,
                        )
                    return "ready", f"Ollama '{entry.model}' hot in RAM"
                except Exception:
                    return "skipped", "Ollama server not running locally"

            if entry.provider == "freeLLMModels":
                base_url = (entry.base_url or getattr(settings, "FREE_LLM_MODELS_BASE_URL", "") or "http://127.0.0.1:31415/v1").strip().rstrip("/")
                if not base_url.endswith("/v1") and "/v1/" not in base_url:
                    base_url = f"{base_url}/v1"
                key = resolve_env_secret(entry.api_key_env, "FREE_LLM_MODELS_API_KEY")
                headers = {"Authorization": f"Bearer {key}"} if key else {}
                try:
                    async with httpx.AsyncClient(timeout=3.0) as client:
                        resp = await client.get(f"{base_url}/models", headers=headers)
                    if resp.status_code == 200:
                        data = resp.json()
                        count = len(data.get("data") or []) if isinstance(data, dict) else 0
                        return "ready", f"FreeLLMAPI gateway hot ({count} models)"
                    if resp.status_code in {401, 403}:
                        return "failed", "FreeLLMAPI running — set FREE_LLM_MODELS_API_KEY"
                    return "failed", f"FreeLLMAPI returned HTTP {resp.status_code}"
                except Exception:
                    return "skipped", f"FreeLLMAPI gateway offline ({base_url})"

            if entry.provider == "groq":
                key = resolve_env_secret(entry.api_key_env, "GROQ_API_KEY")
                return ("ready", f"Groq ({entry.model}) key active") if key else ("skipped", "GROQ_API_KEY not set")
            if entry.provider == "gemini":
                key = resolve_env_secret(entry.api_key_env, "GEMINI_API_KEY")
                return ("ready", f"Gemini ({entry.model}) key active") if key else ("skipped", "GEMINI_API_KEY not set")
            if entry.provider in {"openai", "openai_compatible"}:
                env_name = entry.api_key_env or ("OPENAI_API_KEY" if entry.provider == "openai" else None)
                key = resolve_env_secret(env_name, "OPENAI_API_KEY" if entry.provider == "openai" else None)
                return ("ready", f"{entry.provider} ({entry.model}) configured") if key else ("skipped", f"{env_name or 'API_KEY'} not set")
            return "skipped", "Configured"

        return "skipped", "Unknown stage"

    async def run_warmup(self) -> dict[str, Any]:
        """Run all engine warmups strictly sequentially so resource contention is avoided."""
        from app.core.pipeline_telemetry import emit_pipeline_stage

        plan = self._build_stage_plan()
        started_at = _now_iso()
        with self._lock:
            self._state = {
                "status": "warming",
                "started_at": started_at,
                "finished_at": None,
                "current_engine_id": plan[0]["id"] if plan else None,
                "progress_pct": 0,
                "engines": [self._public_stage(s) for s in plan],
            }
        await self._broadcast_update()

        total = max(len(plan), 1)
        any_failed = False

        for idx, stage in enumerate(plan):
            eng_id = stage["id"]
            with self._lock:
                self._state["current_engine_id"] = eng_id
                self._state["engines"][idx]["status"] = "warming"
                self._state["engines"][idx]["detail"] = "Warming up..."
            await self._broadcast_update()
            await emit_pipeline_stage(
                task_id="WARMUP-BOOT",
                task_type="Engine Warmup",
                node=stage["stage"],
                label=stage["title"],
                status="running",
                node_pct=35,
                overall_pct=round((idx / total) * 100),
                subtitle=f"Warming {stage['provider']}/{stage['model']}",
                route=stage["id"],
            )

            t0 = time.perf_counter()
            try:
                status_out, detail = await self._run_stage(stage)
            except (asyncio.CancelledError, KeyboardInterrupt):
                raise
            except BaseException as exc:
                status_out = "failed"
                detail = str(exc) or type(exc).__name__
                logger.warning("Engine warmup stage %s failed: %s", eng_id, detail)

            elapsed_ms = round((time.perf_counter() - t0) * 1000)
            if status_out == "failed":
                any_failed = True

            with self._lock:
                self._state["engines"][idx]["status"] = status_out
                self._state["engines"][idx]["latency_ms"] = elapsed_ms
                self._state["engines"][idx]["detail"] = detail[:180]
                self._state["progress_pct"] = round(((idx + 1) / total) * 100)
            await self._broadcast_update()
            await emit_pipeline_stage(
                task_id="WARMUP-BOOT",
                task_type="Engine Warmup",
                node=stage["stage"],
                label=stage["title"],
                status="error" if status_out == "failed" else ("skipped" if status_out == "skipped" else "completed"),
                node_pct=100,
                overall_pct=round(((idx + 1) / total) * 100),
                subtitle=detail[:120],
                route=stage["id"],
                latency_ms=elapsed_ms,
            )

        finished_at = _now_iso()
        final_status = "degraded" if any_failed else "ready"
        with self._lock:
            self._state["status"] = final_status
            self._state["finished_at"] = finished_at
            self._state["current_engine_id"] = None
            self._state["progress_pct"] = 100
        await self._broadcast_update()
        logger.info("Sequential engine warmup finished: status=%s total=%d", final_status, len(plan))
        return self.get_snapshot()

    def start_background_warmup(self) -> asyncio.Task:
        with self._lock:
            if self._task is not None and not self._task.done():
                return self._task
            self._task = asyncio.create_task(self.run_warmup())
            return self._task


_warmup_service: EngineWarmupService | None = None


def get_engine_warmup_service() -> EngineWarmupService:
    global _warmup_service
    if _warmup_service is None:
        _warmup_service = EngineWarmupService()
    return _warmup_service
