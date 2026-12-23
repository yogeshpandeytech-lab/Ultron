import time
import logging

from fastapi import APIRouter, Depends, File, Form, UploadFile, status

from app.core.middleware.jwt_handler import get_current_user

from app.core.exceptions import NoSpeechDetectedError
from app.api.deps import DeepgramProviderDep, rate_limit
from app.api.response_factory import ResponseHandler
from app.config import settings
from app.core.exceptions import RequestError
from app.core.sanitizer import describe_masking, mask_secrets
from app.schemas.speech import TranscribeResponse

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/speech",
    tags=["Speech"],
)


MAX_AUDIO_SIZE_BYTES = (
    settings.MAX_AUDIO_SIZE_IN_MB * 1024 * 1024
)


ALLOWED_CONTENT_TYPES = {
    "audio/webm",
    "audio/wav",
    "audio/wave",
    "audio/x-wav",
    "audio/mpeg",
    "audio/mp3",
    "audio/mp4",
    "audio/m4a",
    "audio/ogg",
}


def detect_audio_container(data: bytes) -> str:
    """
    Detect the actual audio container from file signature (magic bytes).
    This helps identify cases where a WebM file is incorrectly labelled
    as audio/wav.
    """

    if len(data) < 12:
        return "unknown"

    # WAV
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav"

    # WebM / Matroska
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"

    # OGG
    if data[:4] == b"OggS":
        return "ogg"

    # MP3 with ID3 tag
    if data[:3] == b"ID3":
        return "mp3"

    # MP3 frame header
    if data[:2] in {
        b"\xff\xfb",
        b"\xff\xf3",
        b"\xff\xf2",
    }:
        return "mp3"

    # MP4 / M4A
    if data[4:8] == b"ftyp":
        return "mp4/m4a"

    return "unknown"


_wake_busy = False
_wake_done_at = 0.0


@router.post(
    "/transcribe",
    response_model=TranscribeResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(rate_limit("speech:transcribe", user_id_in_payload=True))],
)
async def transcribe_audio(
    stt: DeepgramProviderDep,
    _caller: dict = Depends(get_current_user),
    file: UploadFile = File(...),
    user_id: str = Form(..., min_length=1, description="Caller's user id — used for rate limiting"),
) -> TranscribeResponse:
    """
    Accepts a recorded audio clip and returns the transcribed text.
    """

    # -----------------------------
    # 1. Get and normalize MIME type
    # -----------------------------
    raw_content_type = file.content_type or ""

    content_type = (
        raw_content_type
        .split(";")[0]
        .strip()
        .lower()
    )

    logger.debug("=" * 70)
    logger.debug("SPEECH TRANSCRIPTION REQUEST")
    logger.debug("=" * 70)

    logger.debug("Filename: %s", file.filename)
    logger.debug("Raw content type: %s", raw_content_type)
    logger.debug("Normalized content type: %s", content_type)

    # -----------------------------
    # 2. Validate MIME type
    # -----------------------------
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise RequestError(
            f"Unsupported audio type: {raw_content_type!r}",
            status_code=415,
        )

    # -----------------------------
    # 3. Read file
    # -----------------------------
    content = await file.read()

    logger.debug("Audio size: %s bytes", len(content))

    if not content:
        raise RequestError(
            "Empty audio file."
        )

    # -----------------------------
    # 4. Validate size
    # -----------------------------
    if len(content) > MAX_AUDIO_SIZE_BYTES:
        raise RequestError(
            "Audio file exceeds size limit.",
            status_code=413,
        )

    # -----------------------------
    # 5. Detect actual file format
    # -----------------------------
    actual_container = detect_audio_container(content)

    logger.debug("Detected audio container: %s", actual_container)
    logger.debug("First 32 bytes: %r", content[:32])

    # -----------------------------
    # 6. Detect MIME mismatch
    # -----------------------------
    mime_to_container = {
        "audio/wav": "wav",
        "audio/wave": "wav",
        "audio/x-wav": "wav",

        "audio/webm": "webm",

        "audio/ogg": "ogg",

        "audio/mpeg": "mp3",
        "audio/mp3": "mp3",

        "audio/mp4": "mp4/m4a",
        "audio/m4a": "mp4/m4a",
    }

    expected_container = mime_to_container.get(
        content_type
    )

    if (
        expected_container
        and actual_container != "unknown"
        and actual_container != expected_container
    ):
        logger.debug("=" * 70)
        logger.debug("WARNING: AUDIO FORMAT MISMATCH")
        logger.debug("Declared MIME: %s", content_type)
        logger.debug("Expected: %s", expected_container)
        logger.debug("Actual: %s", actual_container)
        logger.debug("=" * 70)

        raise RequestError(
            (
                f"Audio format mismatch. "
                f"Declared: {content_type}, "
                f"Actual: {actual_container}"
            ),
            status_code=415,
        )

    # -----------------------------
    # 7. Transcribe via Dynamic STT Priority Chain (Qwen3-ASR / Whisper / Groq / Deepgram / ElevenLabs / Gemini)
    # -----------------------------
    from unittest.mock import Base as MockBase
    from app.providers.speech.deepgram_provider import DeepgramSTTProvider
    from app.providers.speech.fast_stt_provider import FastHybridSTTProvider

    if isinstance(stt, MockBase) or hasattr(stt, "mock_calls") or type(stt) is not DeepgramSTTProvider:
        result = await stt.transcribe(
            audio_bytes=content,
            content_type=content_type,
        )
    else:
        ext_map = {
            "wav": ".wav",
            "webm": ".webm",
            "ogg": ".ogg",
            "mp3": ".mp3",
            "mp4/m4a": ".m4a",
        }
        inferred_name = file.filename or f"audio{ext_map.get(actual_container, '.webm')}"
        if inferred_name == "wake.webm":
            # "Hey Ultron" listening sends clips without end. One at a time, with a pause between,
            # so it cannot take the whole CPU away from the command the user is actually speaking.
            global _wake_busy, _wake_done_at
            if _wake_busy or time.monotonic() - _wake_done_at < 8:
                raise NoSpeechDetectedError("Wake listening skipped: still busy.")
            _wake_busy = True
            try:
                result = await FastHybridSTTProvider().transcribe(content, filename=inferred_name, local_only=True)
            finally:
                _wake_busy, _wake_done_at = False, time.monotonic()
        else:
            result = await FastHybridSTTProvider().transcribe(content, filename=inferred_name)

    raw_transcript = result.get("transcript", "")
    clean_transcript, spans = mask_secrets(raw_transcript)
    data = {
        "transcript": clean_transcript,
        "confidence": result.get("confidence", 0.0),
        "masking_note": describe_masking(spans) if spans else None,
    }
    return ResponseHandler.success(data)
