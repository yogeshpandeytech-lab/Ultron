from __future__ import annotations

import asyncio
import base64
import hmac
import io
import json
import logging
import re
import time
import wave
from uuid import UUID, uuid4

from collections.abc import Callable
from typing import Any
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.api.deps import ChatServiceDep, DbDep, UserDep
from app.api.v1.devices import hash_pairing_code
from app.communication.websocket_manager import websocket_manager
from app.config import settings
from app.core.exceptions import AppException, TokenExpiredError, UnauthorizedError
from app.core.middleware.jwt_handler import ROLE_MAP, _decode_token
from app.core.origin_validation import validate_websocket_handshake
from app.core.sanitizer import mask_secrets
from app.core.security import ROLE_CLAIM
from app.nexus.application.factory import build_nexus_orchestrator
from app.nexus.application.fast_router import FastIntentRouter, is_invented_transcript, is_screen_action
from app.nexus.application.transcript_fix import fix_transcript
from app.nexus.application.llm_adapter import NexusLLMAdapter
from app.nexus.application.orchestrator import is_sensitive_window
from app.nexus.application.spoken_status import narrate
from app.services.contact_learner import answer_contact_question
from app.nexus.application.voice_approval import parse_decision
from app.services.live_memory import remember
from app.services.laptop_watch import expand_order
from app.nexus.domain.events import NexusCommandProgress, NexusCommandResult
from app.nexus.infrastructure.redis_repository import NexusRedisRepository
from app.nexus.infrastructure.transport import WebSocketNexusTransport
from app.providers.llm.orchestrator import LLMOrchestrator
from app.core.fallback_notifier import reset_fallback_callback, set_fallback_callback
from app.core.pipeline_telemetry import emit_pipeline_stage
from app.providers.speech.early_transcriber import EarlyTranscriber
from app.services.model_router_service import get_model_router_service
from app.providers.speech.local_first_tts import chunk_text_for_tts
from app.providers.speech.fast_stt_provider import FastHybridSTTProvider
from app.providers.speech.local_first_tts import LocalFirstTTSProvider
from app.providers.speech.tts_edge_provider import EdgeTTSProvider
from app.providers.speech.tts_kokoro_provider import KokoroTTSProvider
from app.repository.sql.device_repo import DeviceRepository
from app.repository.sql.user_repo import UserRepository

router = APIRouter()
logger = logging.getLogger(__name__)

# Throttled in-memory timestamps for MSSQL last_seen_at updates (at most once per 60s)
_device_last_db_seen: dict[str, float] = {}

_repository = NexusRedisRepository()
_transport = WebSocketNexusTransport()
_llm_adapter = NexusLLMAdapter(LLMOrchestrator())
_orchestrator = build_nexus_orchestrator(
    llm_generate=_llm_adapter.generate,
    transport=_transport,
    vision_analyze=_llm_adapter.analyze_screen,
)
_stt_provider = FastHybridSTTProvider()
_tts_provider = LocalFirstTTSProvider(
    local_provider=KokoroTTSProvider(),
    fallback_provider=EdgeTTSProvider(),
)


def _authenticated_identity(websocket: WebSocket) -> tuple[str, str] | None:
    access_token = websocket.query_params.get("access_token")
    if not access_token:
        return None

    try:
        payload = _decode_token(access_token)
    except (TokenExpiredError, UnauthorizedError):
        return None

    role_raw = payload.get(ROLE_CLAIM, payload.get("role"))
    role = ROLE_MAP.get(role_raw, role_raw)
    user_id = payload.get("UserId")
    if role not in {"user", "admin"} or user_id is None:
        return None
    return str(user_id), role


async def _user_has_feature(db: DbDep, user_id: str, feature_name: str) -> bool:
    return await UserRepository(db).has_feature(int(user_id), feature_name)


async def _user_can_use_voice(db: DbDep, user_id: str, role: str) -> bool:
    if role == "admin":
        return True
    return (
        await _user_has_feature(db, user_id, "nexus.realtime")
        and await _user_has_feature(db, user_id, "nexus.chat")
    )


def _pcm16_to_wav_bytes(pcm_bytes: bytes, *, rate: int = 16000, channels: int = 1) -> bytes:
    """Wrap raw 16-bit signed PCM audio into a canonical WAV container for STT providers."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(max(8000, int(rate)))
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


async def say_to_owner(text: str) -> None:
    """Say something ULTRON noticed by itself (laptop watch)."""
    from app.services.laptop_watch import say

    await say(text, lambda line: _tts_provider.generate_speech(line, language="hi"), _orchestrator.is_working)


_STOP_WORK_RE = re.compile(
    r"^(?:ultron[, ]*)?(?:please\s+)?(?:stop|cancel|abort|ruko|ruk\s*ja+o?|rok\s*do|rehne\s*do|band\s*k(?:a)?ro|kaam\s+(?:rok\s*do|band\s*k(?:a)?ro)"
    r"|रुको|रुक\s*जाओ|रोक\s*दो|रहने\s*दो|बंद\s*करो)(?:\s+(?:it|now|the\s+task|this|task|abhi))?[.!।]*$",
    re.IGNORECASE,
)

# Voice turns whose task keeps running after the user started to speak again.
_background_voice_tasks: set[asyncio.Task] = set()


def _let_go_of_voice_task(task: asyncio.Task | None, user_id: str) -> bool:
    """Speaking silences ULTRON's voice, but must not kill a task it is carrying out. True if it was only talking."""
    if task is None or task.done():
        return False
    if _orchestrator.is_working(user_id):
        _background_voice_tasks.add(task)
        task.add_done_callback(_background_voice_tasks.discard)
        return False
    task.cancel()
    return True


def _make_early_transcriber(rate: int = 16000) -> EarlyTranscriber:
    """Create an EarlyTranscriber bound to a fixed sample rate without loop closure aliasing."""
    sample_rate = max(8000, int(rate))

    async def _run_early_stt(pcm_snapshot: bytes) -> str:
        wav_bytes = _pcm16_to_wav_bytes(pcm_snapshot, rate=sample_rate)
        # A local model cannot be stopped once started, so early guesses would pile up on the CPU
        # and push the real transcription past its time limit.
        chain = get_model_router_service().get_chain("stt")
        if chain and chain[0].is_local:
            return ""
        res = await _stt_provider.transcribe(wav_bytes, filename="early.wav")
        return str(res.get("transcript") or "")

    return EarlyTranscriber(transcribe_fn=_run_early_stt, rate=sample_rate)


async def _handle_audio(
    *,
    connection,
    audio_bytes: bytes,
    user_id: str,
    conversation_id: str | None,
    chat_service: ChatServiceDep,
    db: DbDep,
    silent_mode: bool = False,
    audio_filename: str = "audio.webm",
    early_transcriber: EarlyTranscriber | None = None,
    open_prompt: tuple[str, str] | None = None,
) -> None:
    voice_task_id = f"VOICE-{uuid4().hex[:6].upper()}"
    await emit_pipeline_stage(
        user_id=user_id,
        task_id=voice_task_id,
        task_type="Voice Command",
        node="ingress",
        label="Voice Ingress",
        status="completed",
        node_pct=100,
        overall_pct=15,
        subtitle=f"Received {len(audio_bytes) // 1024 or 1}KB audio frame",
        route=f"user:{user_id}",
    )
    await emit_pipeline_stage(
        user_id=user_id,
        task_id=voice_task_id,
        task_type="Voice Command",
        node="stt",
        label="STT Engine",
        status="running",
        node_pct=45,
        overall_pct=30,
        subtitle="Transcribing speech stream...",
        route="stt_chain",
    )
    await websocket_manager.send_json(
        connection,
        {"type": "nexus.voice.status", "status": "processing", "message": "Transcribing your voice..."},
    )
    t_stt0 = time.perf_counter()
    transcription_result: dict[str, Any] | None = None
    try:
        if early_transcriber is not None:
            early_text = await early_transcriber.take()
            if early_text:
                transcription_result = {
                    "transcript": early_text,
                    "provider": "early_transcriber",
                    "language": "auto",
                    "early_wait_ms": early_transcriber.stats.wait_ms,
                }
        if transcription_result is None:
            transcription_result = await _stt_provider.transcribe(audio_bytes, filename=audio_filename)
    except AppException as exc:
        await emit_pipeline_stage(
            user_id=user_id,
            task_id=voice_task_id,
            task_type="Voice Command",
            node="stt",
            label="STT Engine",
            status="error",
            node_pct=100,
            overall_pct=30,
            subtitle=exc.message,
            latency_ms=round((time.perf_counter() - t_stt0) * 1000),
        )
        logger.warning("Voice transcription failed: %s", exc.message)
        await websocket_manager.send_json(
            connection,
            {"type": "nexus.error", "error_code": exc.error_code, "message": exc.message},
        )
        return
    except Exception:
        logger.exception("Voice transcription encountered an unexpected error")
        await websocket_manager.send_json(
            connection,
            {
                "type": "nexus.error",
                "error_code": "TRANSCRIPTION_FAILED",
                "message": "Could not transcribe audio. Please ensure microphone input is clear.",
            },
        )
        return

    transcription = str(transcription_result.get("transcript", "")).strip()
    if not transcription or is_invented_transcript(transcription):
        await websocket_manager.send_json(
            connection,
            {"type": "nexus.error", "error_code": "NO_SPEECH", "message": "No clear speech detected. Please speak again."},
        )
        return

    stt_ms = round((time.perf_counter() - t_stt0) * 1000)
    await emit_pipeline_stage(
        user_id=user_id,
        task_id=voice_task_id,
        task_type="Voice Command",
        node="stt",
        label="STT Engine",
        status="completed",
        node_pct=100,
        overall_pct=45,
        subtitle=f"{transcription_result.get('provider', 'stt')} ({transcription_result.get('language', 'auto')}): {transcription[:50]}",
        route=str(transcription_result.get("provider", "stt")),
        latency_ms=stt_ms,
    )
    # Speech-to-text mishears and speech rambles: a model turns it into a clear instruction first.
    # Commands already understood as they are (and approvals) skip this, so they stay instant.
    order = expand_order(transcription)  # "jawab bhej do": the reply ULTRON spoke about
    is_order = order != transcription
    transcription = order
    if (
        not is_order
        and not (open_prompt and parse_decision(transcription) is not None)
        and FastIntentRouter().match_plan(transcription) is None
    ):
        await websocket_manager.send_json(
            connection,
            {"type": "nexus.voice.status", "status": "processing", "message": "Understanding your instruction..."},
        )
        corrected = await fix_transcript(transcription)
        if corrected != transcription:
            logger.info("Transcript corrected by model (%d -> %d chars)", len(transcription), len(corrected))
            transcription = corrected
    await websocket_manager.send_json(
        connection,
        {"type": "nexus.voice.transcript", "text": transcription},
    )
    # ULTRON asked "save Neeraj as a contact?": a spoken yes/no answers that first.
    contact_reply = None if open_prompt else await answer_contact_question(user_id, transcription)
    if contact_reply is not None:
        await websocket_manager.send_json(connection, {"type": "nexus.voice.response", "text": contact_reply})
        try:
            await websocket_manager.send_bytes(connection, await _tts_provider.generate_speech(contact_reply, language="hi"))
        except Exception as exc:
            logger.debug("Could not speak the contact answer: %s", type(exc).__name__)
        await websocket_manager.send_json(
            connection, {"type": "nexus.voice.status", "status": "idle", "message": contact_reply}
        )
        return
    # ULTRON just asked "N cheezein review ke liye hain, dikhaun?" (services/review_items.py): yes opens the list.
    from app.services import review_items

    review_answer = None if open_prompt else review_items.answer_to_reminder(user_id, transcription)
    if review_answer is not None:
        reply = "Yeh rahi list." if review_answer else "Theek hai, baad mein dekh lijiye. Ghanti ke icon mein sab rahega."
        if review_answer:
            await websocket_manager.send_json(connection, {"type": "review.show"})
        await websocket_manager.send_json(connection, {"type": "nexus.voice.response", "text": reply})
        try:
            await websocket_manager.send_bytes(connection, await _tts_provider.generate_speech(reply, language="hi"))
        except Exception as exc:
            logger.debug("Could not speak the review answer: %s", type(exc).__name__)
        await websocket_manager.send_json(connection, {"type": "nexus.voice.status", "status": "idle", "message": reply})
        return
    # An approval prompt was on screen when the user started speaking: "approve" / "cancel" answers it.
    decision = parse_decision(transcription) if open_prompt else None
    if open_prompt and decision is not None:
        plan_id, segment_id = open_prompt
        await websocket_manager.send_json(
            connection, {"type": "nexus.task.confirmation_decided", "plan_id": plan_id, "approved": decision}
        )

        async def _run_voice_decision() -> None:
            try:
                decided = await _orchestrator.confirm_task_segment(
                    user_id=user_id, plan_id=plan_id, segment_id=segment_id, approved=decision
                )
                await websocket_manager.send_to_user(user_id, decided, channel="nexus")
            except Exception as exc:
                logger.error("Voice approval failed for user %s: %s", user_id, type(exc).__name__)
                await websocket_manager.send_to_user(
                    user_id,
                    {"type": "nexus.task.failed", "plan_id": plan_id, "error": str(exc), "message": str(exc)},
                    channel="nexus",
                )

        # Its own task: speaking again must not cancel the work that was just approved.
        _orchestrator.register_task(user_id, asyncio.create_task(_run_voice_decision()))
        await websocket_manager.send_json(
            connection, {"type": "nexus.voice.status", "status": "idle", "message": "Standing by for voice input."}
        )
        return
    if _orchestrator.is_working(user_id):
        # A task is running: "stop" ends it, anything else is a further instruction for it.
        if _STOP_WORK_RE.match(transcription):
            await websocket_manager.send_json(connection, await _orchestrator.abort_task(user_id=user_id))
            note = "Theek hai, kaam rok diya."
        else:
            _orchestrator.add_live_instruction(user_id, transcription)
            note = "Samajh gaya, isi kaam mein jod raha hoon."
        logger.info("Voice during a running task: %s", "stop" if note.startswith("Theek") else "added to the task")
        await websocket_manager.send_json(connection, {"type": "nexus.voice.response", "text": note})
        await websocket_manager.send_json(
            connection, {"type": "nexus.voice.status", "status": "idle", "message": note}
        )
        return
    await websocket_manager.send_json(
        connection,
        {"type": "nexus.voice.status", "status": "thinking", "message": "ULTRON is processing..."},
    )

    async def _reopen_mic_once_working() -> None:
        """Hands-free listens only while the voice state is idle, so free it as soon as the task runs."""
        for _ in range(120):
            await asyncio.sleep(0.5)
            if turn_task is None or turn_task.done():
                return
            if _orchestrator.is_working(user_id):
                await asyncio.sleep(1.0)  # an instant command answers by itself
                if _orchestrator.is_working(user_id) and not turn_task.done():
                    await websocket_manager.send_json(
                        connection,
                        {"type": "nexus.voice.status", "status": "idle", "message": "Working. You can keep talking."},
                    )
                return

    turn_task = asyncio.current_task()
    mic_task = asyncio.create_task(_reopen_mic_once_working())
    _background_voice_tasks.add(mic_task)
    mic_task.add_done_callback(_background_voice_tasks.discard)
    replying = False

    async def _speak_update(text: str, voice_text: str) -> None:
        audio = await _tts_provider.generate_speech(voice_text, language="hi")
        if replying or turn_task is None or turn_task.done():
            return
        # The app skips the sound that follows while the user is speaking or a reply is playing.
        await websocket_manager.send_json(connection, {"type": "nexus.voice.progress", "text": text})
        await websocket_manager.send_bytes(connection, audio)

    if not silent_mode:
        status_task = asyncio.create_task(
            narrate(user_id, _speak_update, lambda: not replying and turn_task is not None and not turn_task.done())
        )
        _background_voice_tasks.add(status_task)
        status_task.add_done_callback(_background_voice_tasks.discard)
    reply_text = ""
    masking_note = None
    try:
        from app.services.operator_rules_service import get_operator_rules_service
        get_operator_rules_service().learn_from_interaction(transcription, source="voice")
    except Exception:
        logger.debug("Operator rule learning from voice skipped", exc_info=True)
    from app.nexus.infrastructure.windows_background import get_foreground_app_name

    fast_match = FastIntentRouter().match(
        transcription,
        active_app=get_foreground_app_name(),
        user_id=user_id,
    )
    if is_order or fast_match is not None or is_screen_action(transcription):
        await emit_pipeline_stage(
            user_id=user_id,
            task_id=voice_task_id,
            task_type="Voice Command",
            node="router",
            label="FastRouter",
            status="completed",
            node_pct=100,
            overall_pct=60,
            subtitle=f"Matched {fast_match.action}" if fast_match else "Screen action",
            route="fast_router",
        )
        try:
            task_result = await _orchestrator.plan_and_execute_task(
                user_id=user_id,
                query=transcription,
            )
            await remember(user_id, "voice", transcription, task_result)
            if isinstance(task_result, dict):
                await websocket_manager.send_json(connection, task_result)
                reply_text = str(
                    task_result.get("summary")
                    or task_result.get("message")
                    or task_result.get("facts_message")
                    or "Action executed."
                )
        except Exception:
            logger.exception("Voice fast-routed task failed")
            await websocket_manager.send_json(
                connection,
                {
                    "type": "nexus.error",
                    "error_code": "PROCESSING_FAILED",
                    "message": "NEXUS Core encountered a temporary processing error. Please try again.",
                },
            )
            return
    else:
        try:
            result = await chat_service.handle_message(
                user_id=user_id,
                conversation_id=conversation_id,
                query=transcription,
                db=db,
                reply_is_spoken=True,
            )
        except AppException as exc:
            logger.warning("Voice chat response failed: %s", exc.message)
            await websocket_manager.send_json(
                connection,
                {"type": "nexus.error", "error_code": exc.error_code, "message": exc.message},
            )
            return
        except Exception:
            logger.exception("Voice chat response failed with unexpected error")
            await websocket_manager.send_json(
                connection,
                {
                    "type": "nexus.error",
                    "error_code": "PROCESSING_FAILED",
                    "message": "NEXUS Core encountered a temporary processing error. Please try again.",
                },
            )
            return

        if getattr(result, "media", None) and isinstance(result.media, dict) and result.media.get("nexus_task"):
            await websocket_manager.send_json(connection, result.media["nexus_task"])
        reply_text = result.answer or "I could not find an answer."
        masking_note = result.masking_note

    replying = True  # from here on the answer itself is spoken
    voice_resp = {"type": "nexus.voice.response", "text": reply_text}
    if masking_note:
        voice_resp["masking_note"] = masking_note
    await websocket_manager.send_json(
        connection,
        voice_resp,
    )
    if silent_mode:
        await emit_pipeline_stage(
            user_id=user_id,
            task_id=voice_task_id,
            task_type="Voice Command",
            node="delivery",
            label="WS Delivery",
            status="completed",
            node_pct=100,
            overall_pct=100,
            subtitle="Delivered text response (silent mode)",
            route="websocket",
        )
        await websocket_manager.send_json(
            connection,
            {"type": "nexus.voice.status", "status": "idle", "message": "Standing by for voice input."},
        )
        return

    await emit_pipeline_stage(
        user_id=user_id,
        task_id=voice_task_id,
        task_type="Voice Command",
        node="tts",
        label="TTS Synthesis",
        status="running",
        node_pct=45,
        overall_pct=82,
        subtitle="Synthesizing spoken audio...",
        route="tts_chain",
    )
    await websocket_manager.send_json(
        connection,
        {"type": "nexus.voice.status", "status": "speaking", "message": "Synthesizing voice response..."},
    )
    t_tts0 = time.perf_counter()
    try:
        from app.persona.voice_sanitizer import prepare_tts_text
        owner_persona = None
        try:
            owner_persona = await chat_service._get_persona_settings(user_id, db)
        except Exception:
            owner_persona = None
        owner_lang = ""
        if owner_persona:
            p_lang = getattr(owner_persona, "primary_language", None)
            if p_lang:
                owner_lang = getattr(p_lang, "value", str(p_lang)).lower()
        stt_lang = (transcription_result.get("language") or "").lower()
        effective_lang = owner_lang or stt_lang or "hinglish"
        is_hinglish_or_hi = effective_lang in ("hinglish", "hi")
        default_fallback = "Aapka kaam ho gaya." if is_hinglish_or_hi else "I have processed your request."
        tts_text = prepare_tts_text(reply_text, max_sentences=4) or default_fallback
        # One sentence at a time: the first one plays while the rest are still being made.
        chunks = chunk_text_for_tts(tts_text, max_chars=90) or [tts_text]
        speech_language = transcription_result.get("language") or effective_lang
        await websocket_manager.send_json(connection, {"type": "nexus.voice.audio_stream", "chunks": len(chunks)})
        for chunk in chunks:
            audio_response = await _tts_provider.generate_speech(chunk, language=speech_language)
            await websocket_manager.send_bytes(connection, audio_response)
        await emit_pipeline_stage(
            user_id=user_id,
            task_id=voice_task_id,
            task_type="Voice Command",
            node="tts",
            label="TTS Synthesis",
            status="completed",
            node_pct=100,
            overall_pct=94,
            subtitle="Voice audio ready",
            route="tts_chain",
            latency_ms=round((time.perf_counter() - t_tts0) * 1000),
        )
        await emit_pipeline_stage(
            user_id=user_id,
            task_id=voice_task_id,
            task_type="Voice Command",
            node="delivery",
            label="WS Delivery",
            status="completed",
            node_pct=100,
            overall_pct=100,
            subtitle="Voice & transcript delivered",
            route="websocket",
        )
    except AppException as exc:
        logger.warning("Voice synthesis failed: %s", exc.message)
        await websocket_manager.send_json(
            connection,
            {
                "type": "nexus.error",
                "error_code": exc.error_code,
                "message": f"Audio synthesis unavailable ({exc.message}). Response displayed in text.",
            },
        )
    except Exception:
        logger.exception("Voice synthesis failed with unexpected error")
        await websocket_manager.send_json(
            connection,
            {
                "type": "nexus.error",
                "error_code": "SYNTHESIS_FAILED",
                "message": "Audio synthesis could not generate voice, but the text response is ready above.",
            },
        )

    await websocket_manager.send_json(
        connection,
        {"type": "nexus.voice.status", "status": "idle", "message": "Standing by for voice input."},
    )


def evaluate_screen_frame_security(
    fg_title: str,
    proc_name: str,
    class_name: str = "",
    is_blocked_flag: bool = False,
) -> tuple[bool, str]:
    """
    Evaluates frame security for remote screen sharing:
    - Desktop rule: ONLY explorer.exe with desktop window class (Progman/WorkerW) (and nothing else empty) is allowed.
    - Everything else that is empty/unknown stays BLOCKED (fail-closed).
    - Windows with titles go through normal is_sensitive_window check.
    Returns (is_sensitive, block_reason).
    """
    if is_blocked_flag:
        return True, "Sensitive window active"

    p_lower = (proc_name or "").strip().lower()
    t_clean = (fg_title or "").strip()
    c_clean = (class_name or "").strip()

    is_desktop = (
        p_lower in ("explorer.exe", "explorer")
        and c_clean in ("Progman", "WorkerW")
    )

    if not p_lower:
        # Unknown/empty process is indeterminate / blocked fail-closed
        return True, "Foreground window indeterminate"

    if not t_clean:
        # Empty title allowed ONLY for explorer desktop class
        if is_desktop:
            return False, ""
        return True, "Foreground window indeterminate"

    if is_sensitive_window(t_clean, p_lower):
        return True, "Sensitive window active"

    return False, ""



def _start_spoken_updates(connection: Any, user_id: str) -> Callable[[], None]:
    """Speak which step a task-bar task is on while it runs. Returns the function that stops it."""
    finished = asyncio.Event()

    async def _speak(screen_text: str, voice_text: str) -> None:
        audio = await _tts_provider.generate_speech(voice_text, language="hi")
        if finished.is_set():
            return
        await websocket_manager.send_json(connection, {"type": "nexus.voice.progress", "text": screen_text})
        await websocket_manager.send_bytes(connection, audio)

    narrator = asyncio.create_task(narrate(user_id, _speak, lambda: not finished.is_set()))
    _background_voice_tasks.add(narrator)
    narrator.add_done_callback(_background_voice_tasks.discard)

    def _stop() -> None:
        finished.set()
        narrator.cancel()

    return _stop

@router.websocket("/ws/nexus")
async def nexus_websocket(
    websocket: WebSocket,
    chat_service: ChatServiceDep,
    db: DbDep,
) -> None:
    """Authenticated NEXUS voice, chat, and desktop-control channel."""
    if not await validate_websocket_handshake(websocket):
        return
    identity = _authenticated_identity(websocket)
    if identity is None:
        await websocket.close(code=1008, reason="Authentication required")
        return
    user_id, role = identity

    platform = websocket.query_params.get("platform", "unknown")
    connection = await websocket_manager.connect(
        websocket,
        user_id=user_id,
        channel="nexus",
        platform=platform,
    )
    auth_watchdog: asyncio.Task | None = None
    fallback_token = None
    # Declared before the try: the finally block reads it even when setup fails early.
    early_transcriber: EarlyTranscriber | None = None
    try:
        client_id = websocket.query_params.get("client_id", str(uuid4()))
        await _repository.set_client_status(
            user_id,
            {
                "status": "online",
                "platform": platform,
                "client_id": client_id,
            },
        )

        connection_start_time = time.time()
        query_device_id = websocket.query_params.get("device_id")
        # If device_id is passed in handshake, client MUST complete nexus.device.auth within 5s
        if query_device_id or websocket.query_params.get("client_type") == "device":
            async def _auth_timeout_watchdog():
                timeout_limit = float(getattr(settings, "DEVICE_AUTH_TIMEOUT_SECONDS", 5.0))
                await asyncio.sleep(timeout_limit)
                if not connection.is_authenticated_device:
                    logger.warning("Device auth watchdog timed out for socket %s", connection.connection_id)
                    try:
                        await websocket.send_json({
                            "type": "nexus.error",
                            "error_code": "AUTH_TIMEOUT",
                            "message": "Device authentication timeout: nexus.device.auth required within 5 seconds",
                        })
                        await websocket.close(code=1008, reason="Device auth timeout")
                    except Exception:
                        pass
            auth_watchdog = asyncio.create_task(_auth_timeout_watchdog())

        async def _emit_fallback(payload: dict) -> None:
            try:
                await websocket_manager.send_to_user(user_id, payload, channel="nexus")
            except Exception:
                pass

        fallback_token = set_fallback_callback(_emit_fallback)
        await websocket.send_json({"type": "nexus.connected"})
        audio_buffer = bytearray()
        early_pcm_buffer = bytearray()
        audio_recording = False
        audio_filename = "audio.webm"
        open_prompt: tuple[str, str] | None = None
        active_voice_task: asyncio.Task | None = None
        while True:
            incoming = await websocket.receive()
            if incoming["type"] == "websocket.disconnect":
                raise WebSocketDisconnect
            if incoming.get("bytes") is not None:
                if not await _user_can_use_voice(db, user_id, role):
                    await websocket.send_json({
                        "type": "nexus.error",
                        "message": "NEXUS voice and chat access is not enabled for this user",
                    })
                    continue
                if not audio_recording:
                    await websocket_manager.send_json(
                        connection,
                        {"type": "nexus.error", "error_code": "AUDIO_NOT_STARTED", "message": "Start a voice turn before sending audio."},
                    )
                    continue
                max_audio_bytes = settings.MAX_AUDIO_SIZE_IN_MB * 1024 * 1024
                if len(audio_buffer) + len(incoming["bytes"]) > max_audio_bytes:
                    audio_buffer.clear()
                    audio_recording = False
                    await websocket_manager.send_json(
                        connection,
                        {"type": "nexus.error", "error_code": "AUDIO_TOO_LARGE", "message": "The voice recording is too large. Please try a shorter turn."},
                    )
                    continue
                audio_buffer.extend(incoming["bytes"])
                continue

            try:
                message = json.loads(incoming.get("text", ""))
            except json.JSONDecodeError:
                await websocket.send_json({"type": "nexus.error", "message": "Invalid JSON message"})
                continue
            message_type = message.get("type")

            # ----------------------------------------------------
            # Multi-Device: In-loop status & permissions re-verification (2s in-memory cache)
            # ----------------------------------------------------
            if connection.is_authenticated_device and connection.db_connection_id:
                cached_dev = websocket_manager.get_cached_device(connection.db_connection_id)
                if cached_dev is None:
                    # Cache miss or expired (>2s): query database
                    dev_repo = DeviceRepository(db)
                    current_dev = await dev_repo.get_by_id(connection.db_connection_id)
                    if not current_dev or current_dev.status != "active":
                        await websocket.send_json({
                            "type": "nexus.error",
                            "error_code": "DEVICE_REVOKED",
                            "message": "Device connection has been revoked or is no longer active",
                        })
                        await websocket.close(code=1008, reason="Device revoked")
                        return
                    try:
                        await db.refresh(current_dev)
                    except Exception:
                        pass

                    try:
                        perms = json.loads(current_dev.permissions) if current_dev.permissions else {}
                    except Exception:
                        perms = {"view_screen": False, "control": False, "files": False}

                    cached_dev = {
                        "status": current_dev.status,
                        "permissions": perms,
                        "paired_connection_id": current_dev.paired_connection_id,
                        "role": current_dev.role,
                        "device_name": current_dev.device_name,
                    }
                    websocket_manager.set_cached_device(connection.db_connection_id, cached_dev)

                    # Throttled update of last_seen_at in DB (at most once per minute)
                    now_sec = time.time()
                    if connection.device_id and now_sec - _device_last_db_seen.get(connection.device_id, 0.0) >= 60.0:
                        _device_last_db_seen[connection.device_id] = now_sec
                        try:
                            await dev_repo.update_last_seen(current_dev.id)
                        except Exception:
                            pass
                else:
                    if cached_dev.get("status") != "active":
                        await websocket.send_json({
                            "type": "nexus.error",
                            "error_code": "DEVICE_REVOKED",
                            "message": "Device connection has been revoked or is no longer active",
                        })
                        await websocket.close(code=1008, reason="Device revoked")
                        return

                # Synchronize permissions and pairing dynamically from cached data (no DB query per frame)
                connection.permissions = cached_dev["permissions"]
                connection.paired_db_connection_id = cached_dev["paired_connection_id"]
                connection.device_role = cached_dev["role"]

                # Refresh Redis presence TTL
                await _repository.set_device_status(
                    connection.device_id or "",
                    {
                        "status": "online",
                        "role": cached_dev["role"],
                        "device_name": cached_dev["device_name"],
                        "user_id": user_id,
                        "db_id": connection.db_connection_id,
                    },
                    ttl=60,
                )

            # ----------------------------------------------------
            # Multi-Device: Device Auth Handshake
            # ----------------------------------------------------
            if message_type == "nexus.device.auth":
                # Enforce auth window from connection start (default 5s)
                auth_limit = float(getattr(settings, "DEVICE_AUTH_TIMEOUT_SECONDS", 5.0))
                if time.time() - connection_start_time > auth_limit:
                    await websocket.send_json({
                        "type": "nexus.error",
                        "error_code": "AUTH_TIMEOUT",
                        "message": f"Device authentication timeout: nexus.device.auth must be sent within {auth_limit}s of connection",
                    })
                    await websocket.close(code=1008, reason="Device auth timeout")
                    return

                auth_dev_id = message.get("device_id")
                auth_dev_secret = message.get("device_secret")
                if not auth_dev_id or not auth_dev_secret:
                    await websocket.send_json({
                        "type": "nexus.error",
                        "error_code": "INVALID_CREDENTIALS",
                        "message": "Both device_id and device_secret are required for device authentication",
                    })
                    await websocket.close(code=1008, reason="Missing credentials")
                    return

                dev_repo = DeviceRepository(db)
                dev_row = await dev_repo.get_by_device_id(user_id=int(user_id), device_id=auth_dev_id)
                if not dev_row or dev_row.status != "active":
                    await websocket.send_json({
                        "type": "nexus.error",
                        "error_code": "DEVICE_INACTIVE",
                        "message": "Device is not registered or not in active status",
                    })
                    await websocket.close(code=1008, reason="Device inactive or revoked")
                    return

                expected_hash = dev_row.device_secret_hash or ""
                provided_hash = hash_pairing_code(auth_dev_secret)
                if not hmac.compare_digest(expected_hash, provided_hash):
                    await websocket.send_json({
                        "type": "nexus.error",
                        "error_code": "UNAUTHORIZED_DEVICE",
                        "message": "Invalid device secret",
                    })
                    await websocket.close(code=1008, reason="Invalid device secret")
                    return

                if auth_watchdog and not auth_watchdog.done():
                    auth_watchdog.cancel()

                connection.device_id = dev_row.device_id
                connection.device_name = dev_row.device_name
                connection.device_role = dev_row.role
                connection.db_connection_id = dev_row.id
                connection.paired_db_connection_id = dev_row.paired_connection_id
                connection.is_authenticated_device = True
                try:
                    connection.permissions = json.loads(dev_row.permissions) if dev_row.permissions else {}
                except Exception:
                    connection.permissions = {"view_screen": False, "control": False, "files": False}

                websocket_manager.set_cached_device(
                    dev_row.id,
                    {
                        "status": "active",
                        "permissions": connection.permissions,
                        "paired_connection_id": dev_row.paired_connection_id,
                        "role": dev_row.role,
                        "device_name": dev_row.device_name,
                    },
                )

                await _repository.set_device_status(
                    dev_row.device_id,
                    {
                        "status": "online",
                        "role": dev_row.role,
                        "device_name": dev_row.device_name,
                        "user_id": user_id,
                        "db_id": dev_row.id,
                    },
                    ttl=60,
                )

                await websocket.send_json({
                    "type": "nexus.device.auth.ok",
                    "device_id": dev_row.device_id,
                    "device_name": dev_row.device_name,
                    "role": dev_row.role,
                    "status": "active",
                    "permissions": connection.permissions,
                })
                continue

            if message_type in ("nexus.voice.interrupt", "nexus.barge_in"):
                _let_go_of_voice_task(active_voice_task, user_id)
                active_voice_task = None
                audio_buffer.clear()
                audio_recording = False
                await websocket_manager.send_json(
                    connection,
                    {"type": "nexus.voice.interrupted", "message": "Voice playback interrupted."},
                )
                await websocket_manager.send_json(
                    connection,
                    {"type": "nexus.voice.status", "status": "idle", "message": "Standing by for voice input."},
                )
                continue

            if message_type == "audio.start":
                if not await _user_can_use_voice(db, user_id, role):
                    await websocket.send_json({
                        "type": "nexus.error",
                        "message": "NEXUS voice and chat access is not enabled for this user",
                    })
                    continue
                # If bot is currently speaking or synthesizing, barge in immediately
                was_talking = _let_go_of_voice_task(active_voice_task, user_id)
                active_voice_task = None
                if was_talking:
                    await websocket_manager.send_json(
                        connection,
                        {"type": "nexus.voice.interrupted", "message": "Voice synthesis cancelled by barge-in."},
                    )
                if audio_recording:
                    await websocket_manager.send_json(
                        connection,
                        {"type": "nexus.error", "error_code": "VOICE_TURN_ALREADY_ACTIVE", "message": "Finish the current voice turn before starting another."},
                    )
                    continue
                content_type = str(message.get("mime_type") or "audio/webm")
                media_type = content_type.split(";", 1)[0].strip().lower()
                if media_type not in {
                    "audio/webm",
                    "audio/ogg",
                    "audio/wav",
                    "audio/x-wav",
                    "audio/mp4",
                    "audio/mpeg",
                    "audio/aac",
                }:
                    await websocket_manager.send_json(
                        connection,
                        {"type": "nexus.error", "error_code": "UNSUPPORTED_AUDIO_TYPE", "message": "The microphone returned an unsupported audio format."},
                    )
                    continue
                _mime_ext_map = {
                    "audio/webm": "audio.webm",
                    "audio/ogg": "audio.ogg",
                    "audio/wav": "audio.wav",
                    "audio/x-wav": "audio.wav",
                    "audio/mp4": "audio.m4a",
                    "audio/mpeg": "audio.mp3",
                    "audio/aac": "audio.m4a",
                }
                audio_filename = _mime_ext_map.get(media_type, "audio.webm")
                audio_buffer.clear()
                early_pcm_buffer.clear()
                if early_transcriber is not None:
                    early_transcriber._discard_early()
                    early_transcriber = None
                if bool(message.get("early_stt", False)):
                    early_transcriber = _make_early_transcriber(int(message.get("rate") or 16000))
                audio_recording = True
                # Only the device that shows the prompt may answer it; a paired controller may not.
                is_controller = connection.is_authenticated_device and connection.device_role == "controller"
                prompt_ids = (str(message.get("confirm_plan_id") or ""), str(message.get("confirm_segment_id") or ""))
                open_prompt = prompt_ids if all(prompt_ids) and not is_controller else None
                await websocket_manager.send_json(
                    connection,
                    {"type": "nexus.voice.status", "status": "listening", "message": "Listening..."},
                )
                continue

            if message_type == "audio.pcm_chunk":
                if not audio_recording:
                    continue
                b64_pcm = str(message.get("pcm_base64") or "")
                if not b64_pcm:
                    continue
                try:
                    pcm_chunk = base64.b64decode(b64_pcm, validate=False)
                except Exception:
                    continue
                if not pcm_chunk:
                    continue
                if early_transcriber is None:
                    early_transcriber = _make_early_transcriber(int(message.get("rate") or 16000))
                max_pcm_bytes = settings.MAX_AUDIO_SIZE_IN_MB * 1024 * 1024
                if len(early_pcm_buffer) + len(pcm_chunk) <= max_pcm_bytes:
                    early_pcm_buffer.extend(pcm_chunk)
                    early_transcriber.feed(pcm_chunk, early_pcm_buffer)
                continue

            if message_type == "audio.cancel":
                # The client heard no speech: drop the turn without transcribing it.
                audio_recording = False
                audio_buffer.clear()
                early_pcm_buffer.clear()
                if early_transcriber is not None:
                    early_transcriber._discard_early()
                    early_transcriber = None
                continue

            if message_type == "audio.end":
                if not audio_recording:
                    await websocket_manager.send_json(
                        connection,
                        {"type": "nexus.error", "error_code": "AUDIO_NOT_STARTED", "message": "There is no active voice turn to finish."},
                    )
                    continue
                audio_recording = False
                if role != "admin" and not await _user_has_feature(db, user_id, "nexus.realtime"):
                    audio_buffer.clear()
                    early_pcm_buffer.clear()
                    if early_transcriber is not None:
                        early_transcriber._discard_early()
                        early_transcriber = None
                    await websocket.send_json({
                        "type": "nexus.error",
                        "message": "NEXUS voice access is not enabled for this user",
                    })
                    continue
                audio_bytes = bytes(audio_buffer)
                pcm_bytes = bytes(early_pcm_buffer)
                audio_buffer.clear()
                early_pcm_buffer.clear()
                turn_early = early_transcriber
                early_transcriber = None
                if (not audio_bytes or len(audio_bytes) < 512) and len(pcm_bytes) >= 512:
                    audio_bytes = _pcm16_to_wav_bytes(pcm_bytes, rate=turn_early.rate if turn_early else 16000)
                    audio_filename = "audio.wav"
                if not audio_bytes or len(audio_bytes) < 512:
                    if turn_early is not None:
                        turn_early._discard_early()
                    await websocket_manager.send_json(
                        connection,
                        {"type": "nexus.error", "error_code": "NO_SPEECH", "message": "No clear speech detected. Please speak closer to the microphone and try again."},
                    )
                    continue
                silent_mode = bool(message.get("silent", False))
                active_voice_task = asyncio.create_task(
                    _handle_audio(
                        connection=connection,
                        audio_bytes=audio_bytes,
                        user_id=user_id,
                        conversation_id=websocket.query_params.get("uuid"),
                        chat_service=chat_service,
                        db=db,
                        silent_mode=silent_mode,
                        audio_filename=audio_filename,
                        early_transcriber=turn_early,
                        open_prompt=open_prompt,
                    )
                )
                continue

            if message_type == "nexus.text.command":
                cmd_text = str(message.get("text") or message.get("command") or message.get("query") or "").strip()
                if not cmd_text:
                    continue
                # Barge-in: interrupt active speech synthesis/playback when typing a command
                # Notice: ONLY speech is cancelled; running orchestrator desktop tasks are NEVER cancelled by typing
                was_talking = _let_go_of_voice_task(active_voice_task, user_id)
                active_voice_task = None
                if was_talking:
                    await websocket_manager.send_json(
                        connection,
                        {"type": "nexus.voice.interrupted", "message": "Interrupted by text command."},
                    )

                # Controller routing: A controller sending text commands MUST go through remote.task policy
                if connection.is_authenticated_device and connection.device_role == "controller":
                    if not connection.paired_db_connection_id:
                        await websocket.send_json({
                            "type": "nexus.error",
                            "error_code": "NOT_PAIRED",
                            "reason": "not_paired",
                            "message": "Controller is not paired with an active target device",
                        })
                        continue

                    target_conn = websocket_manager.get_connection_by_db_id(connection.paired_db_connection_id)
                    if not target_conn:
                        await websocket.send_json({
                            "type": "nexus.error",
                            "error_code": "TARGET_OFFLINE",
                            "reason": "target_offline",
                            "message": "Paired target device is currently offline",
                        })
                        continue

                    target_perms = target_conn.permissions or {}
                    if not target_perms.get("control", False):
                        await websocket.send_json({
                            "type": "nexus.error",
                            "error_code": "PERMISSION_DENIED",
                            "reason": "control_off",
                            "message": "Target device has not granted 'control' permission",
                        })
                        continue

                    if cmd_text == "/stop" or cmd_text.startswith("/stop "):
                        await websocket_manager.send_json(
                            target_conn,
                            {
                                "type": "nexus.task.abort",
                                "plan_id": message.get("plan_id"),
                            },
                        )
                        await websocket.send_json({
                            "type": "remote.command.status",
                            "status": "aborted",
                            "detail": "Emergency stop forwarded to target device",
                        })
                        continue

                    raw_cmd = cmd_text
                    if raw_cmd.startswith("/search "):
                        raw_cmd = f"search the web for {raw_cmd[8:].strip()}"
                    elif raw_cmd.startswith("/open "):
                        raw_cmd = f"open application {raw_cmd[6:].strip()}"
                    elif raw_cmd.startswith("/task "):
                        raw_cmd = raw_cmd[6:].strip()

                    clean_q, _ = mask_secrets(raw_cmd)
                    dev_repo = DeviceRepository(db)
                    await dev_repo.log_activity(
                        connection_id=connection.db_connection_id,
                        user_id=int(user_id) if str(user_id).isdigit() else 1,
                        action="REMOTE_TASK",
                        risk="medium",
                        detail=f"Controller '{connection.device_name}' dispatched remote slash command: {clean_q}",
                    )
                    await db.commit()

                    await websocket_manager.send_json(
                        target_conn,
                        {
                            "type": "nexus.task",
                            "query": clean_q,
                            "parameters": message.get("parameters", {}),
                            "from_controller_id": connection.device_id,
                            "from_controller_name": connection.device_name,
                            "controller_connection_id": connection.connection_id,
                            "is_remote": True,
                        },
                    )
                    await websocket.send_json({
                        "type": "remote.task.dispatched",
                        "target_device_id": target_conn.device_id,
                        "target_device_name": target_conn.device_name,
                    })
                    continue

                # Local/target execution: Emergency slash command handling
                if cmd_text == "/stop" or cmd_text.startswith("/stop "):
                    try:
                        res = await _orchestrator.abort_task(
                            user_id=user_id,
                            plan_id=message.get("plan_id"),
                        )
                        await websocket_manager.send_to_user(user_id, res, channel="nexus")
                    except Exception as e:
                        await websocket.send_json({"type": "nexus.error", "message": str(e)})
                    continue

                if cmd_text.startswith("/search "):
                    cmd_text = f"search the web for {cmd_text[8:].strip()}"
                elif cmd_text.startswith("/open "):
                    cmd_text = f"open application {cmd_text[6:].strip()}"
                elif cmd_text.startswith("/task "):
                    cmd_text = cmd_text[6:].strip()

                # Normalize message to nexus.task so it executes with identical planner,
                # risk policy, safe words, and target-only confirmations
                message["type"] = "nexus.task"
                message_type = "nexus.task"
                message["query"] = cmd_text
                # Fall through to nexus.task block below

            if message_type == "nexus.heartbeat":
                await _repository.set_client_status(
                    user_id,
                    {
                        "status": "online",
                        "platform": platform,
                        "client_id": client_id,
                    },
                )
                await websocket.send_json({"type": "nexus.heartbeat.ack"})
                continue

            if message_type == "nexus.task":
                if role != "admin" and not await _user_has_feature(db, user_id, "nexus.chat"):
                    await websocket.send_json({
                        "type": "nexus.error",
                        "message": "NEXUS chat access is not enabled for this user",
                    })
                    continue

                # Execute through the segmented planner in background so the WebSocket loop
                # continues reading incoming command results and screen frames from the desktop client
                query_str = message.get("query", "")
                clean_query, _ = mask_secrets(query_str)
                query_str = clean_query
                provided_params = message.get("parameters", {})

                # Load owner's persona settings and safe word / Redis session roast override
                try:
                    persona_settings = await chat_service._get_persona_settings(user_id, db)
                except Exception as exc:
                    logger.error("Failed to load persona settings for user %s: %s", user_id, type(exc).__name__)
                    await websocket.send_json({
                        "type": "nexus.error",
                        "error": "Failed to load persona settings",
                        "message": "Failed to load persona settings",
                    })
                    continue
                from app.persona.safe_words import is_safe_word_triggered
                is_safe = is_safe_word_triggered(query_str)
                session_roast_override = None
                if is_safe:
                    session_roast_override = 0
                conv_id = websocket.query_params.get("uuid")
                if conv_id:
                    try:
                        session_roast_key = f"persona:session_roast:{user_id}:{conv_id}"
                        if is_safe:
                            await _repository.redis.set(session_roast_key, "0", ex=3600)
                        else:
                            cached = await _repository.redis.get(session_roast_key)
                            if cached is not None:
                                session_roast_override = int(cached)
                    except Exception as exc:
                        logger.error("Failed to access session roast in redis: %s", type(exc).__name__)
                elif is_safe:
                    session_roast_override = 0

                # A typed yes/no in the task bar answers ULTRON's "save as contact?" question.
                contact_reply = await answer_contact_question(user_id, query_str)
                if contact_reply is not None:
                    await websocket_manager.send_json(
                        connection, {"type": "nexus.task.completed", "status": "completed", "summary": contact_reply}
                    )
                    continue

                async def _run_task() -> None:
                    try:
                        is_remote = bool(message.get("is_remote"))
                        # Say aloud which step is running, as voice requests already do (not in silent mode).
                        spoken = None if is_remote or message.get("silent") else _start_spoken_updates(connection, user_id)
                        try:
                            task_res = await _orchestrator.plan_and_execute_task(
                                user_id=user_id,
                                query=query_str,
                                provided_params=provided_params,
                                persona_settings=persona_settings,
                                session_roast_override=session_roast_override,
                                target_permissions=connection.permissions,
                                is_remote=is_remote,
                            )
                        finally:
                            if spoken is not None:
                                spoken()
                        await remember(user_id, "remote task" if is_remote else "task", query_str, task_res)

                        # Check if task was dispatched remotely by a paired controller
                        ctrl_conn_id = message.get("controller_connection_id")
                        ctrl_conn = websocket_manager._connections.get(ctrl_conn_id) if ctrl_conn_id else None

                        if is_remote and ctrl_conn:
                            if isinstance(task_res, dict) and task_res.get("error_code") == "PERMISSION_DENIED":
                                await websocket.send_json(task_res)
                                await websocket_manager.send_json(ctrl_conn, task_res)
                                return

                            if isinstance(task_res, dict) and task_res.get("type") == "nexus.task.waiting_confirmation":
                                # High-risk actions & shell_exec: approval prompt is routed to TARGET device; controller sees status only
                                await websocket.send_json(task_res)
                                await websocket_manager.send_json(ctrl_conn, {
                                    "type": "nexus.command.status",
                                    "status": "waiting_confirmation",
                                    "plan_id": task_res.get("plan_id"),
                                    "action": task_res.get("action"),
                                    "detail": f"Action '{task_res.get('action')}' requires confirmation on target device.",
                                })
                                return
                            else:
                                await websocket.send_json(task_res)
                                await websocket_manager.send_json(ctrl_conn, task_res)
                        else:
                            from app.services import approval_voice

                            question = approval_voice.prepare(task_res)  # waiting for approval: ask aloud too
                            await websocket_manager.send_to_user(user_id, task_res, channel="nexus")
                            await approval_voice.speak(user_id, question)

                        # Persist task turn to MSSQL database (user_bot_chat) for historical timeline
                        if user_id and str(user_id).isdigit():
                            async def _persist_task() -> None:
                                try:
                                    from app.db.session import SessionMaker
                                    from app.repository.sql.chat_repo import (
                                        ChatRepository,
                                    )
                                    async with SessionMaker() as session:
                                        repo = ChatRepository(session)
                                        summary = (
                                            (task_res.get("summary") if isinstance(task_res, dict) else None)
                                            or "Task execution finished."
                                        )
                                        await repo.save_chat_turn(
                                            user_id=int(user_id),
                                            user_message=f"⚡ {query_str}",
                                            assistant_message=summary,
                                        )
                                except Exception as err:
                                    logger.warning("Could not persist task turn to DB: %s", type(err).__name__)

                            asyncio.create_task(_persist_task())
                    except Exception as e:
                        logger.error("Error executing task for user %s: %s", user_id, type(e).__name__)
                        try:
                            from app.persona.facts_wrapper import wrap_task_result
                            from app.nexus.domain.segmented_plan import SegmentedTaskPlan
                            p_params = _orchestrator._get_plan_persona_params(
                                SegmentedTaskPlan(
                                    user_id=user_id,
                                    goal=query_str,
                                    created_at=time.time(),
                                    persona_settings=persona_settings,
                                    session_roast_override=session_roast_override,
                                )
                            )
                            wrapped_error = wrap_task_result(
                                facts_string=str(e),
                                is_error=True,
                                roast_level=p_params["roast_level"],
                                language=p_params["language"],
                                nickname=p_params["nickname"],
                                banter_while_working=p_params["banter_while_working"],
                                persona_enabled=p_params["persona_enabled"],
                            )
                            await websocket_manager.send_to_user(
                                user_id,
                                {
                                    "type": "nexus.task.failed",
                                    "error": wrapped_error,
                                },
                                channel="nexus",
                            )
                        except Exception:
                            pass

                t = asyncio.create_task(_run_task())
                _orchestrator.register_task(user_id, t)
                continue

            if message_type == "nexus.task.abort":
                if connection.is_authenticated_device and connection.device_role == "controller":
                    if not connection.paired_db_connection_id:
                        await websocket.send_json({
                            "type": "nexus.error",
                            "error_code": "NOT_PAIRED",
                            "reason": "not_paired",
                            "message": "Controller cannot abort tasks when not paired with an active target device",
                        })
                        continue
                    target_conn = websocket_manager.get_connection_by_db_id(connection.paired_db_connection_id)
                    if target_conn:
                        await websocket_manager.send_json(
                            target_conn,
                            {
                                "type": "nexus.task.abort",
                                "plan_id": message.get("plan_id"),
                            },
                        )
                try:
                    res = await _orchestrator.abort_task(
                        user_id=user_id,
                        plan_id=message.get("plan_id"),
                    )
                    await websocket_manager.send_to_user(user_id, res, channel="nexus")
                except Exception as e:
                    logger.error("Error aborting task for user %s: %s", user_id, type(e).__name__)
                    try:
                        await websocket.send_json({
                            "type": "nexus.error",
                            "message": str(e),
                        })
                    except Exception:
                        pass
                continue

            if message_type == "nexus.task.clarification_reply":
                if role != "admin" and not await _user_has_feature(db, user_id, "nexus.chat"):
                    await websocket.send_json({
                        "type": "nexus.error",
                        "message": "NEXUS chat access is not enabled for this user",
                    })
                    continue

                plan_id = str(message.get("plan_id", ""))
                raw_answers = message.get("answers", {})
                answers = {
                    k: (mask_secrets(v)[0] if isinstance(v, str) else v)
                    for k, v in raw_answers.items()
                }

                async def _run_clarification() -> None:
                    try:
                        clarified_res = await _orchestrator.provide_task_clarification(
                            user_id=user_id,
                            plan_id=plan_id,
                            clarification_answers=answers,
                        )
                        await websocket_manager.send_to_user(user_id, clarified_res, channel="nexus")
                        # A task started from chat shows its outcome there too, like after an approval.
                        from app.services.routes.chat_service import post_outcome_to_chat

                        await post_outcome_to_chat(plan_id, clarified_res)
                        await remember(user_id, "answer to ULTRON's question", str(answers.get("instruction") or answers.get("action") or "answered"), clarified_res)
                    except Exception as e:
                        logger.error("Error providing clarification for user %s: %s", user_id, type(e).__name__)

                t = asyncio.create_task(_run_clarification())
                _orchestrator.register_task(user_id, t)
                continue

            if message_type == "nexus.task.confirm":
                if role != "admin" and not await _user_has_feature(db, user_id, "nexus.chat"):
                    await websocket.send_json({
                        "type": "nexus.error",
                        "message": "NEXUS chat access is not enabled for this user",
                    })
                    continue

                if connection.is_authenticated_device and connection.device_role == "controller":
                    logger.warning(
                        "Controller %s attempted to approve high-risk task confirmation: plan_id=%s",
                        connection.device_id,
                        message.get("plan_id"),
                    )
                    try:
                        dev_repo = DeviceRepository(db)
                        await dev_repo.log_activity(
                            connection_id=connection.db_connection_id,
                            user_id=int(user_id) if str(user_id).isdigit() else 1,
                            action="CONFIRM_REJECTED",
                            risk="high",
                            detail=f"Controller cannot approve high-risk task confirmation; target-only approval required (plan_id={message.get('plan_id')})",
                        )
                        await db.commit()
                    except Exception as err:
                        logger.warning("Could not log confirm rejection: %s", err)

                    await websocket.send_json({
                        "type": "nexus.error",
                        "error_code": "PERMISSION_DENIED",
                        "reason": "target_only_confirm",
                        "message": "High-risk task confirmation must come only from the target device",
                    })
                    continue

                confirm_plan_id = str(message.get("plan_id", ""))
                confirm_segment_id = str(message.get("segment_id", ""))
                approved = bool(message.get("approved", False))

                async def _run_confirmation() -> None:
                    try:
                        decided = await _orchestrator.confirm_task_segment(
                            user_id=user_id,
                            plan_id=confirm_plan_id,
                            segment_id=confirm_segment_id,
                            approved=approved,
                        )
                        await websocket_manager.send_to_user(user_id, decided, channel="nexus")
                        from app.services.routes.chat_service import post_outcome_to_chat

                        await post_outcome_to_chat(confirm_plan_id, decided)
                        await remember(user_id, "approval", decided.get("goal") or f"{'approved' if approved else 'declined'} a waiting task", decided)
                        if not approved and connection.paired_db_connection_id:
                            c_conn = websocket_manager.get_connection_by_db_id(connection.paired_db_connection_id)
                            if c_conn:
                                await websocket_manager.send_json(
                                    c_conn,
                                    {
                                        "type": "remote.task.cancelled",
                                        "plan_id": confirm_plan_id,
                                        "cancelled_by": "target",
                                        "reason": "declined",
                                        "message": "Declined by Target device",
                                    },
                                )
                    except Exception as e:
                        logger.error("Error confirming task step for user %s: %s", user_id, type(e).__name__)
                        try:
                            await websocket_manager.send_to_user(
                                user_id,
                                {
                                    "type": "nexus.task.failed",
                                    "plan_id": confirm_plan_id,
                                    "error": str(e),
                                    "message": str(e),
                                },
                                channel="nexus",
                            )
                        except Exception:
                            pass

                t = asyncio.create_task(_run_confirmation())
                _orchestrator.register_task(user_id, t)
                continue

            # ----------------------------------------------------
            # Multi-Device: Remote Control & View Handlers
            # ----------------------------------------------------
            if message_type == "remote.task":
                if not connection.is_authenticated_device or connection.device_role != "controller":
                    await websocket.send_json({
                        "type": "nexus.error",
                        "error_code": "FORBIDDEN",
                        "reason": "not_controller",
                        "message": "Only authenticated controller devices may dispatch remote tasks",
                    })
                    continue

                # Rate limit remote messages per connection
                now_sec = time.time()
                connection.remote_msg_timestamps = [t for t in connection.remote_msg_timestamps if now_sec - t < 60.0]
                if len(connection.remote_msg_timestamps) >= settings.REMOTE_MSG_RATE_LIMIT:
                    await websocket.send_json({
                        "type": "nexus.error",
                        "error_code": "RATE_LIMITED",
                        "message": f"Remote message rate limit exceeded (max {settings.REMOTE_MSG_RATE_LIMIT} msgs/min)",
                    })
                    continue
                connection.remote_msg_timestamps.append(now_sec)

                if not connection.paired_db_connection_id:
                    await websocket.send_json({
                        "type": "nexus.error",
                        "error_code": "NOT_PAIRED",
                        "reason": "not_paired",
                        "message": "Controller is not paired with an active target device",
                    })
                    continue

                target_conn = websocket_manager.get_connection_by_db_id(connection.paired_db_connection_id)
                if not target_conn:
                    await websocket.send_json({
                        "type": "nexus.error",
                        "error_code": "TARGET_OFFLINE",
                        "reason": "target_offline",
                        "message": "Paired target device is currently offline",
                    })
                    continue

                # Check 'control' permission on TARGET device (single source of truth)
                target_perms = target_conn.permissions or {}
                if not target_perms.get("control", False):
                    await websocket.send_json({
                        "type": "nexus.error",
                        "error_code": "PERMISSION_DENIED",
                        "reason": "control_off",
                        "message": "Target device has not granted 'control' permission",
                    })
                    continue

                raw_query = message.get("query", "")
                clean_q, _ = mask_secrets(raw_query)
                dev_repo = DeviceRepository(db)
                await dev_repo.log_activity(
                    connection_id=connection.db_connection_id,
                    user_id=int(user_id),
                    action="REMOTE_TASK",
                    risk="medium",
                    detail=f"Controller '{connection.device_name}' dispatched remote task: {clean_q}",
                )
                await db.commit()

                # Dispatch remote task to target device socket
                await websocket_manager.send_json(
                    target_conn,
                    {
                        "type": "nexus.task",
                        "query": clean_q,
                        "parameters": message.get("parameters", {}),
                        "from_controller_id": connection.device_id,
                        "from_controller_name": connection.device_name,
                        "controller_connection_id": connection.connection_id,
                        "is_remote": True,
                    },
                )
                await websocket.send_json({
                    "type": "remote.task.dispatched",
                    "target_device_id": target_conn.device_id,
                    "target_device_name": target_conn.device_name,
                })
                continue

            if message_type == "remote.view.start":
                if not connection.is_authenticated_device or connection.device_role != "controller":
                    await websocket.send_json({
                        "type": "nexus.error",
                        "error_code": "FORBIDDEN",
                        "reason": "not_controller",
                        "message": "Only authenticated controller devices may start screen view",
                    })
                    continue

                if not connection.paired_db_connection_id:
                    await websocket.send_json({
                        "type": "nexus.error",
                        "error_code": "NOT_PAIRED",
                        "reason": "not_paired",
                        "message": "Controller is not paired with an active target device",
                    })
                    continue

                target_conn = websocket_manager.get_connection_by_db_id(connection.paired_db_connection_id)
                if not target_conn:
                    await websocket.send_json({
                        "type": "nexus.error",
                        "error_code": "TARGET_OFFLINE",
                        "reason": "target_offline",
                        "message": "Paired target device is currently offline",
                    })
                    continue

                if not target_conn.permissions.get("view_screen", False):
                    await websocket.send_json({
                        "type": "nexus.error",
                        "error_code": "PERMISSION_DENIED",
                        "reason": "view_screen_off",
                        "message": "Target device has not granted 'view_screen' permission",
                    })
                    continue

                connection.is_viewing = True

                # Notify target device that it is actively being viewed
                await websocket_manager.send_json(
                    target_conn,
                    {
                        "type": "remote.viewer.active",
                        "active": True,
                        "controller_name": connection.device_name,
                        "controller_id": connection.device_id,
                    },
                )

                dev_repo = DeviceRepository(db)
                await dev_repo.log_activity(
                    connection_id=connection.db_connection_id,
                    user_id=int(user_id),
                    action="REMOTE_VIEW_START",
                    risk="low",
                    detail=f"Controller '{connection.device_name}' started remote view of '{target_conn.device_name}'",
                )
                await db.commit()

                await websocket.send_json({
                    "type": "remote.view.started",
                    "target_device_id": target_conn.device_id,
                    "target_device_name": target_conn.device_name,
                })
                continue

            if message_type == "remote.view.stop":
                if not connection.is_authenticated_device or connection.device_role not in ("controller", "target"):
                    await websocket.send_json({
                        "type": "nexus.error",
                        "error_code": "FORBIDDEN",
                        "message": "Only authenticated devices may stop screen view",
                    })
                    continue

                if connection.device_role == "target":
                    # Target operator stopped remote viewing of their screen
                    if connection.paired_db_connection_id:
                        ctrl_conn = websocket_manager.get_connection_by_db_id(connection.paired_db_connection_id)
                        if ctrl_conn:
                            ctrl_conn.is_viewing = False
                            await websocket_manager.send_json(
                                ctrl_conn,
                                {
                                    "type": "remote.view.stopped",
                                    "reason": "target_stopped",
                                    "message": "Screen sharing was stopped by target device operator",
                                },
                            )
                    dev_repo = DeviceRepository(db)
                    await dev_repo.log_activity(
                        connection_id=connection.db_connection_id,
                        user_id=int(user_id),
                        action="REMOTE_VIEW_STOP",
                        risk="low",
                        detail=f"Target '{connection.device_name}' stopped remote view",
                    )
                    await db.commit()
                    await websocket.send_json({"type": "remote.view.stopped"})
                    continue

                # Controller stopped remote viewing
                connection.is_viewing = False
                if connection.paired_db_connection_id:
                    target_conn = websocket_manager.get_connection_by_db_id(connection.paired_db_connection_id)
                    if target_conn:
                        await websocket_manager.send_json(
                            target_conn,
                            {
                                "type": "remote.viewer.active",
                                "active": False,
                                "controller_name": connection.device_name,
                                "controller_id": connection.device_id,
                            },
                        )

                dev_repo = DeviceRepository(db)
                await dev_repo.log_activity(
                    connection_id=connection.db_connection_id,
                    user_id=int(user_id),
                    action="REMOTE_VIEW_STOP",
                    risk="low",
                    detail=f"Controller '{connection.device_name}' stopped remote view",
                )
                await db.commit()

                await websocket.send_json({"type": "remote.view.stopped"})
                continue

            if message_type == "nexus.task.workflows":
                workflows = _orchestrator.list_learned_workflows(user_id)
                await websocket.send_json({
                    "type": "nexus.task.workflows.list",
                    "workflows": workflows,
                })
                continue

            if (
                message_type in {
                    "nexus.command.confirm",
                    "nexus.command.cancel",
                    "nexus.command.progress",
                    "nexus.command.result",
                }
                and role != "admin"
                and not await _user_has_feature(db, user_id, "nexus.chat")
            ):
                await websocket.send_json({
                    "type": "nexus.error",
                    "message": "NEXUS chat access is not enabled for this user",
                })
                continue

            if message_type == "nexus.command.confirm":
                if connection.is_authenticated_device and connection.device_role == "controller":
                    logger.warning(
                        "Controller %s attempted to approve command confirm: command_id=%s",
                        connection.device_id,
                        message.get("command_id"),
                    )
                    try:
                        dev_repo = DeviceRepository(db)
                        await dev_repo.log_activity(
                            connection_id=connection.db_connection_id,
                            user_id=int(user_id) if str(user_id).isdigit() else 1,
                            action="CONFIRM_REJECTED",
                            risk="high",
                            detail=f"Controller cannot approve command confirmation; target-only approval required (command_id={message.get('command_id')})",
                        )
                        await db.commit()
                    except Exception as err:
                        logger.warning("Could not log confirm rejection: %s", err)

                    await websocket.send_json({
                        "type": "nexus.error",
                        "error_code": "PERMISSION_DENIED",
                        "reason": "target_only_confirm",
                        "message": "High-risk command confirmation must come only from the target device",
                    })
                    continue

                command_id = UUID(str(message.get("command_id")))
                command = await _orchestrator.confirm_command(
                    authenticated_user_id=user_id,
                    command_id=command_id,
                )
                await websocket.send_json({"type": "nexus.command.confirmed", "command_id": str(command.id)})
            elif message_type == "nexus.command.cancel":
                command_id = UUID(str(message.get("command_id")))

                # Target cancellation: cancels task and immediately stops remote view
                if connection.device_role == "target":
                    if connection.paired_db_connection_id:
                        c_conn = websocket_manager.get_connection_by_db_id(connection.paired_db_connection_id)
                        if c_conn:
                            c_conn.is_viewing = False
                            await websocket_manager.send_json(
                                c_conn,
                                {
                                    "type": "remote.task.cancelled",
                                    "command_id": str(command_id),
                                    "cancelled_by": "target",
                                    "message": "Target operator cancelled command and terminated view",
                                },
                            )
                elif connection.device_role == "controller":
                    # Controller cancelling its own task
                    if connection.paired_db_connection_id:
                        t_conn = websocket_manager.get_connection_by_db_id(connection.paired_db_connection_id)
                        if t_conn:
                            await websocket_manager.send_json(
                                t_conn,
                                {
                                    "type": "nexus.command.cancelled",
                                    "command_id": str(command_id),
                                    "cancelled_by": "controller",
                                },
                            )

                command = await _orchestrator.cancel_command(
                    authenticated_user_id=user_id,
                    command_id=command_id,
                )
                await websocket.send_json({"type": "nexus.command.cancelled", "command_id": str(command.id)})
            elif message_type == "nexus.command.progress":
                progress = NexusCommandProgress.model_validate(message)
                await _orchestrator.mark_running(
                    authenticated_user_id=user_id,
                    command_id=progress.command_id,
                )
            elif message_type == "nexus.command.result":
                result = NexusCommandResult.model_validate(message)
                command = await _orchestrator.handle_result(
                    authenticated_user_id=user_id,
                    result=result,
                )
                _transport.resolve_command_result(str(result.command_id), message)
                await websocket.send_json(
                    {
                        "type": "nexus.command.completed",
                        "command_id": str(command.id),
                        "status": command.status.value,
                    }
                )
            elif message_type == "nexus.screen.frame":
                # Frame size cap
                raw_frame = message.get("data", "")
                max_bytes = getattr(settings, "REMOTE_SCREEN_MAX_FRAME_BYTES", 2 * 1024 * 1024)
                if len(raw_frame) > max_bytes:
                    await websocket.send_json({
                        "type": "nexus.error",
                        "error_code": "FRAME_TOO_LARGE",
                        "message": f"Screen frame exceeds maximum allowed size ({max_bytes} bytes)",
                    })
                    continue

                # Frame FPS cap with jitter tolerance
                now_ts = time.time()
                max_fps = getattr(settings, "REMOTE_SCREEN_MAX_FPS", 30)
                min_interval = (1.0 / max_fps) * 0.7 if max_fps > 0 else 0.02
                if now_ts - connection.last_frame_timestamp < min_interval:
                    # Drop frame silently to respect FPS rate cap
                    continue
                connection.last_frame_timestamp = now_ts

                # ----------------------------------------------------
                # Server-Side Sensitive Window Shield verification
                # Before relaying target's frame to controller, evaluate is_sensitive_window.
                # If sensitive or foreground is missing/indeterminate: DROP frame (fail closed),
                # send remote.view.blocked {reason} to controller and target on transition, log FRAME_BLOCKED once.
                # ----------------------------------------------------
                fg_title = str(message.get("foreground") or message.get("foreground_title") or message.get("window_title") or "").strip()
                proc_name = str(message.get("process_name") or message.get("process") or "").strip()
                class_name = str(message.get("class_name") or message.get("window_class") or "").strip()
                is_blocked_flag = message.get("blocked") in ("sensitive_window", "foreground_indeterminate", "indeterminate_process", "indeterminate_title")

                is_sensitive, block_reason = evaluate_screen_frame_security(
                    fg_title=fg_title,
                    proc_name=proc_name,
                    class_name=class_name,
                    is_blocked_flag=is_blocked_flag,
                )

                if is_sensitive:
                    block_payload = {
                        "type": "remote.view.blocked",
                        "reason": block_reason,
                    }

                    # Deduplicate shield messages: only send and log on transition from visible -> blocked
                    if not connection.is_view_blocked:
                        connection.is_view_blocked = True
                        # Send to target
                        await websocket.send_json(block_payload)

                        # Send to controller
                        if connection.paired_db_connection_id:
                            ctrl_conn = websocket_manager.get_connection_by_db_id(connection.paired_db_connection_id)
                            if ctrl_conn and ctrl_conn.is_viewing:
                                await websocket_manager.send_json(ctrl_conn, block_payload)

                        # Security audit logging: record FRAME_BLOCKED once per blocked episode
                        try:
                            dev_repo = DeviceRepository(db)
                            await dev_repo.log_activity(
                                connection_id=connection.db_connection_id,
                                user_id=int(user_id),
                                action="FRAME_BLOCKED",
                                risk="medium",
                                detail=f"Frame dropped by server shield: process='{proc_name}', title='{fg_title}' ({block_reason})",
                            )
                            await db.commit()
                        except Exception as log_err:
                            logger.warning("Failed to log FRAME_BLOCKED activity: %s", log_err)

                    req_id = str(message.get("request_id", ""))
                    if req_id:
                        _transport.resolve_screen(req_id, {"blocked": True, "reason": block_reason})
                        await websocket.send_json({"type": "nexus.screen.frame.ack", "request_id": req_id, "blocked": True})
                    continue

                # Transition from blocked -> visible: send remote.view.resumed
                if connection.is_view_blocked:
                    connection.is_view_blocked = False
                    resume_payload = {"type": "remote.view.resumed"}
                    await websocket.send_json(resume_payload)
                    if connection.paired_db_connection_id:
                        ctrl_conn = websocket_manager.get_connection_by_db_id(connection.paired_db_connection_id)
                        if ctrl_conn and ctrl_conn.is_viewing:
                            await websocket_manager.send_json(ctrl_conn, resume_payload)

                # Relay frame to paired controller ONLY (frames are never stored or logged)
                if connection.paired_db_connection_id:
                    ctrl_conn = websocket_manager.get_connection_by_db_id(connection.paired_db_connection_id)
                    if ctrl_conn and ctrl_conn.is_viewing and connection.permissions.get("view_screen", False):
                        await websocket_manager.send_json(
                            ctrl_conn,
                            {
                                "type": "remote.screen.frame",
                                "data": raw_frame,
                                "request_id": message.get("request_id"),
                                "from_target_id": connection.device_id,
                            },
                        )

                req_id = str(message.get("request_id", "") or "")
                if req_id:
                    _transport.resolve_screen(req_id, message)
                    await websocket.send_json({"type": "nexus.screen.frame.ack", "request_id": req_id})
            else:
                await websocket.send_json({"type": "nexus.error", "message": "Unknown message type"})
    except WebSocketDisconnect:
        pass
    except AppException as exc:
        logger.warning("NEXUS request failed", extra={"error_code": exc.error_code})
        try:
            await websocket_manager.send_json(
                connection,
                {"type": "nexus.error", "error_code": exc.error_code, "message": exc.message},
            )
        except Exception:
            pass
    except (ValueError, PermissionError, ValidationError) as exc:
        try:
            await websocket.send_json({"type": "nexus.error", "message": str(exc)})
        except Exception:
            pass
    except Exception as exc:
        logger.warning("Unexpected exception in NEXUS WebSocket: %s", exc)
        try:
            await websocket_manager.send_json(
                connection,
                {"type": "nexus.error", "error_code": "INTERNAL_ERROR", "message": f"NEXUS voice service encountered an error: {exc}"},
            )
        except Exception:
            pass
    finally:
        if early_transcriber is not None:
            early_transcriber._discard_early()
        if fallback_token is not None:
            reset_fallback_callback(fallback_token)
        if auth_watchdog and not auth_watchdog.done():
            auth_watchdog.cancel()
        try:
            if connection.is_authenticated_device and connection.device_id:
                await _repository.delete_device_status(connection.device_id)
                if connection.is_viewing and connection.paired_db_connection_id:
                    t_conn = websocket_manager.get_connection_by_db_id(connection.paired_db_connection_id)
                    if t_conn:
                        try:
                            await websocket_manager.send_json(t_conn, {
                                "type": "remote.viewer.active",
                                "active": False,
                                "controller_name": connection.device_name,
                            })
                        except Exception:
                            pass
        finally:
            websocket_manager.disconnect(connection)
            await _repository.delete_client_status(user_id)


# =============================================================================
# ULT-106: Macro Recorder REST API
# =============================================================================


class MacroCreateOrReplayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=120)
    goal: str = Field(default="", max_length=500)
    steps: list[dict[str, Any]] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    macro_id: str | None = None
    action: str | None = None
    provided_params: dict[str, Any] = Field(default_factory=dict)


@router.get("/api/v1/nexus/macros")
async def list_nexus_macros(current_user: UserDep) -> dict[str, Any]:
    """List saved multi-step macros/workflows for the current user."""
    user_id = str(current_user.get("user_id") or current_user.get("id") or "default")
    return {"macros": _orchestrator.list_macros(user_id=user_id)}


@router.post("/api/v1/nexus/macros")
async def create_or_replay_nexus_macro(
    payload: MacroCreateOrReplayRequest,
    current_user: UserDep,
) -> dict[str, Any]:
    """Save a new macro or replay an existing macro with 0 LLM planning calls."""
    user_id = str(current_user.get("user_id") or current_user.get("id") or "default")
    if payload.action == "replay" or (payload.macro_id and not payload.steps):
        if not payload.macro_id:
            raise HTTPException(status_code=422, detail="macro_id is required to replay a macro.")
        try:
            res = await _orchestrator.replay_macro(
                user_id=user_id,
                macro_id=payload.macro_id,
                provided_params=payload.provided_params,
            )
            return {"status": "replayed", "macro_id": payload.macro_id, "result": res}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    if not payload.steps:
        raise HTTPException(status_code=422, detail="steps must be non-empty when creating a macro.")

    macro = _orchestrator.record_macro(
        user_id=user_id,
        name=payload.name or payload.goal or "Custom Macro",
        goal=payload.goal,
        steps=payload.steps,
        keywords=payload.keywords or None,
    )
    if macro is None:
        raise HTTPException(status_code=422, detail="Failed to record macro.")
    return {"status": "saved", "macro": macro.model_dump(mode="json")}


@router.delete("/api/v1/nexus/macros/{macro_id}")
async def delete_nexus_macro(macro_id: str, _current_user: UserDep) -> dict[str, Any]:
    """Delete a saved macro by ID."""
    deleted = _orchestrator.delete_macro(macro_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Macro '{macro_id}' not found.")
    return {"status": "deleted", "macro_id": macro_id}


@router.get("/api/v1/nexus/rules")
async def list_owner_rules(_current_user: UserDep) -> dict[str, Any]:
    """List owner-learned behavioral rules."""
    from app.services.operator_rules_service import get_operator_rules_service
    return {"rules": get_operator_rules_service().list_rules()}


@router.post("/api/v1/nexus/rules")
async def add_owner_rule(payload: dict[str, Any], _current_user: UserDep) -> dict[str, Any]:
    """Add or update an owner behavioral rule."""
    from app.services.operator_rules_service import get_operator_rules_service
    rule_text = str(payload.get("rule") or "").strip()
    if not rule_text:
        raise HTTPException(status_code=422, detail="rule is required.")
    entry = get_operator_rules_service().add_or_update_rule(
        rule_text,
        category=str(payload.get("category") or "general_intelligence"),
        learned_from=str(payload.get("learned_from") or "manual"),
    )
    return {"status": "saved", "rule": entry}


@router.patch("/api/v1/nexus/rules/{rule_id}")
async def toggle_owner_rule(rule_id: str, payload: dict[str, Any], _current_user: UserDep) -> dict[str, Any]:
    """Enable or disable an owner behavioral rule."""
    from app.services.operator_rules_service import get_operator_rules_service
    updated = get_operator_rules_service().toggle_rule(rule_id, bool(payload.get("active", True)))
    if not updated:
        raise HTTPException(status_code=404, detail=f"Rule '{rule_id}' not found.")
    return {"rule": updated}


@router.delete("/api/v1/nexus/rules/{rule_id}")
async def delete_owner_rule(rule_id: str, _current_user: UserDep) -> dict[str, Any]:
    """Delete an owner behavioral rule."""
    from app.services.operator_rules_service import get_operator_rules_service
    if not get_operator_rules_service().delete_rule(rule_id):
        raise HTTPException(status_code=404, detail=f"Rule '{rule_id}' not found.")
    return {"status": "deleted", "rule_id": rule_id}


@router.get("/api/v1/nexus/app-notes")
async def list_app_notes(_current_user: UserDep) -> dict[str, Any]:
    """List per-app contextual rules scoped strictly to each named application."""
    from app.services.app_notes_service import get_app_notes_service
    return {"apps": get_app_notes_service().list_apps()}


@router.post("/api/v1/nexus/app-notes")
async def add_app_note(payload: dict[str, Any], _current_user: UserDep) -> dict[str, Any]:
    """Add an app-scoped instruction (e.g. for Outlook, Chrome, Notepad)."""
    from app.services.app_notes_service import get_app_notes_service
    app_name = str(payload.get("app") or "").strip()
    note = str(payload.get("note") or "").strip()
    if not app_name or not note:
        raise HTTPException(status_code=422, detail="'app' and 'note' are required.")
    try:
        saved = get_app_notes_service().add_note(app_name, note)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "saved", **saved}


@router.delete("/api/v1/nexus/app-notes/{app_name}")
async def delete_app_notes(app_name: str, _current_user: UserDep) -> dict[str, Any]:
    """Remove all saved notes for a specific application."""
    from app.services.app_notes_service import get_app_notes_service
    if not get_app_notes_service().remove_app(app_name):
        raise HTTPException(status_code=404, detail=f"No notes found for '{app_name}'.")
    return {"status": "deleted", "app": app_name}
