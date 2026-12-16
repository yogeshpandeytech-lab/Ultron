from app.core.origin_validation import validate_websocket_handshake

import logging
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from app.communication.edge_socket_manager import manager
from app.api.deps import ChatServiceDep, DbDep
from app.core.middleware.jwt_handler import ROLE_MAP, _decode_token
from app.core.security import ROLE_CLAIM
from app.core.exceptions import TokenExpiredError, UnauthorizedError
from app.providers.speech.deepgram_provider import DeepgramSTTProvider
from app.providers.speech.tts_kokoro_provider import KokoroTTSProvider
from app.core.sanitizer import mask_secrets

router = APIRouter()
logger = logging.getLogger(__name__)

stt_provider = DeepgramSTTProvider()
tts_provider = KokoroTTSProvider()
BUFFER_THRESHOLD = 32000  # 1 second of 16kHz audio

@router.websocket("/ws/jarvis")
async def websocket_jarvis_endpoint(
    websocket: WebSocket,
    chat_service: ChatServiceDep,
    db: DbDep,
):
    if not await validate_websocket_handshake(websocket):
        return
    access_token = websocket.query_params.get("access_token")
    if not access_token:
        await websocket.close(code=1008, reason="Authentication required")
        return

    try:
        token_payload = _decode_token(access_token)
    except (TokenExpiredError, UnauthorizedError):
        await websocket.close(code=1008, reason="Invalid token")
        return

    role_raw = token_payload.get(ROLE_CLAIM, token_payload.get("role"))
    role = ROLE_MAP.get(role_raw, role_raw)
    user_id = token_payload.get("UserId")
    if role not in {"user", "admin"} or user_id is None:
        await websocket.close(code=1008, reason="Invalid token claims")
        return

    user_id = str(user_id)
    # Connect and send welcome message to frontend
    await manager.connect(websocket)
    audio_buffer = bytearray()

    try:
        while True:
            # 1. RECEIVE AUDIO FROM FRONTEND
            data = await websocket.receive_bytes()
            audio_buffer.extend(data)

            if len(audio_buffer) >= BUFFER_THRESHOLD:
                # Backend system logs bhi frontend ko bhejna
                await manager.send_json({"type": "system", "status": "processing", "message": "Listening..."}, websocket)
                
                # 2. STT (Faster-Whisper)
                transcription_result = await stt_provider.transcribe(
                    bytes(audio_buffer),
                    "audio/raw;encoding=signed-integer;bits=16;rate=16000;channels=1",
                )
                raw_transcript = transcription_result["transcript"]
                transcription, _ = mask_secrets(raw_transcript)
                audio_buffer.clear()

                if transcription:
                    # Frontend ko batao STT ne kya suna
                    await manager.send_json({"type": "transcript", "text": transcription}, websocket)
                    logger.info("STT transcription received (length=%d)", len(transcription))
                    
                    await manager.send_json({"type": "system", "status": "thinking", "message": "NEXUS is thinking..."}, websocket)

                    # Use the same RAG/chat pipeline as text chat.
                    result = await chat_service.handle_message(
                        user_id=user_id,
                        conversation_id=websocket.query_params.get("uuid"),
                        query=transcription,
                        db=db,
                    )
                    jarvis_reply_text = result.answer or "I could not find an answer."
                    
                    # Frontend ko AI ka text reply bhejo
                    await manager.send_json({"type": "ai_response", "text": jarvis_reply_text}, websocket)
                    logger.info("NEXUS reply generated (length=%d)", len(jarvis_reply_text))

                    await manager.send_json({"type": "system", "status": "speaking", "message": "Generating audio..."}, websocket)

                    # 4. TTS (Kokoro)
                    from app.persona.voice_sanitizer import prepare_tts_text
                    tts_text = prepare_tts_text(jarvis_reply_text, max_sentences=2) or "I have processed your request."
                    ai_audio_bytes = await tts_provider.generate_speech(tts_text)
                    
                    # Frontend ko final audio bytes bhejo taaki wo play kar sake
                    await manager.send_audio_bytes(ai_audio_bytes, websocket)
                    
                    await manager.send_json({"type": "system", "status": "idle", "message": "Waiting for command."}, websocket)

    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception as e:
        logger.error(f"WebSocket Error: {e}")
        await websocket.close()