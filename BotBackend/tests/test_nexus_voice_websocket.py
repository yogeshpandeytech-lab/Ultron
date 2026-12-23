import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

os.environ["DEBUG"] = "false"

from app.api.v1.nexus import _authenticated_identity, _handle_audio, _user_has_feature
from app.core.exceptions import AppException
from app.schemas.chat import TurnResponse


def test_authenticated_identity_rejects_missing_token():
    websocket = MagicMock()
    websocket.query_params = {}
    assert _authenticated_identity(websocket) is None


def test_authenticated_identity_accepts_valid_payload():
    websocket = MagicMock()
    websocket.query_params = {"access_token": "valid.token"}

    with patch("app.api.v1.nexus._decode_token") as mock_decode:
        mock_decode.return_value = {
            "UserId": "42",
            "role": "admin",
        }
        identity = _authenticated_identity(websocket)
        assert identity == ("42", "admin")


def test_authenticated_identity_rejects_invalid_role():
    websocket = MagicMock()
    websocket.query_params = {"access_token": "valid.token"}

    with patch("app.api.v1.nexus._decode_token") as mock_decode:
        mock_decode.return_value = {
            "UserId": "42",
            "role": "guest",
        }
        assert _authenticated_identity(websocket) is None


@pytest.mark.asyncio
async def test_user_has_feature_queries_user_repository():
    mock_db = MagicMock()
    with patch("app.api.v1.nexus.UserRepository") as mock_repo_cls:
        mock_repo = MagicMock()
        mock_repo.has_feature = AsyncMock(return_value=True)
        mock_repo_cls.return_value = mock_repo

        has_feat = await _user_has_feature(mock_db, "42", "nexus.realtime")
        assert has_feat is True
        mock_repo.has_feature.assert_awaited_once_with(42, "nexus.realtime")


@pytest.mark.asyncio
async def test_handle_audio_runs_stt_chat_tts_pipeline_and_sends_wav():
    connection = MagicMock()
    mock_db = MagicMock()
    mock_chat_service = MagicMock()
    mock_chat_service.handle_message = AsyncMock(
        return_value=TurnResponse(
            query="hello nexus",
            answer="Good morning, Operator.",
            chunks=[],
        )
    )

    with (
        patch("app.api.v1.nexus._stt_provider.transcribe", new_callable=AsyncMock) as mock_stt,
        patch("app.api.v1.nexus._tts_provider.generate_speech", new_callable=AsyncMock) as mock_tts,
        patch("app.api.v1.nexus.websocket_manager.send_json", new_callable=AsyncMock) as mock_send_json,
        patch("app.api.v1.nexus.websocket_manager.send_bytes", new_callable=AsyncMock) as mock_send_bytes,
    ):
        mock_stt.return_value = {"transcript": "hello nexus", "language": "en"}
        mock_tts.return_value = b"RIFF....WAVEfmt...."

        await _handle_audio(
            connection=connection,
            audio_bytes=b"sample_webm_bytes",
            user_id="42",
            conversation_id="conv-1",
            chat_service=mock_chat_service,
            db=mock_db,
        )

        # STT called with audio
        mock_stt.assert_awaited_once_with(b"sample_webm_bytes", filename="audio.webm")

        # Chat service called with transcribed query
        mock_chat_service.handle_message.assert_awaited_once_with(
            user_id="42",
            conversation_id="conv-1",
            query="hello nexus",
            db=mock_db,
            reply_is_spoken=True,
        )

        # TTS called with answer
        mock_tts.assert_awaited_once_with(
            "Good morning, Operator.",
            language="en",
        )

        # Sent binary WAV audio
        mock_send_bytes.assert_awaited_once_with(connection, b"RIFF....WAVEfmt....")

        # Verified status sequence sent
        sent_types = [call.args[1]["type"] for call in mock_send_json.call_args_list]
        assert "nexus.voice.status" in sent_types
        assert "nexus.voice.transcript" in sent_types
        assert "nexus.voice.response" in sent_types


@pytest.mark.asyncio
async def test_handle_audio_handles_stt_failure_gracefully():
    connection = MagicMock()
    mock_db = MagicMock()
    mock_chat_service = MagicMock()

    with (
        patch("app.api.v1.nexus._stt_provider.transcribe", new_callable=AsyncMock) as mock_stt,
        patch("app.api.v1.nexus.websocket_manager.send_json", new_callable=AsyncMock) as mock_send_json,
    ):
        mock_stt.side_effect = AppException(
            error_code="STT_FAILED",
            message="Speech recognition failure",
            status_code=500,
        )

        await _handle_audio(
            connection=connection,
            audio_bytes=b"sample_corrupted_audio",
            user_id="42",
            conversation_id="conv-1",
            chat_service=mock_chat_service,
            db=mock_db,
        )

        error_call = [
            call.args[1] for call in mock_send_json.call_args_list if call.args[1].get("type") == "nexus.error"
        ]
        assert len(error_call) == 1
        assert error_call[0]["error_code"] == "STT_FAILED"
        mock_chat_service.handle_message.assert_not_called()


@pytest.mark.asyncio
async def test_redis_repository_client_status_is_resilient_when_redis_is_down():
    from app.nexus.infrastructure.redis_repository import NexusRedisRepository

    repo = NexusRedisRepository()
    mock_redis = MagicMock()
    mock_redis.set = AsyncMock(side_effect=ConnectionError("Redis down"))
    mock_redis.get = AsyncMock(side_effect=ConnectionError("Redis down"))
    mock_redis.delete = AsyncMock(side_effect=ConnectionError("Redis down"))
    repo.redis = mock_redis

    await repo.set_client_status("1", {"status": "online"})
    assert await repo.get_client_status("1") is None
    await repo.delete_client_status("1")

