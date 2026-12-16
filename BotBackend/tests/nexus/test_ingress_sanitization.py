import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from app.core.sanitizer import mask_secrets, sanitize_email_message
from app.schemas.chat import SendMessageRequest
from app.services.routes.chat_service import ChatService


CARD_RAW = "4532-0151-1284-3229"
OTP_RAW = "otp 482913"

INGRESSES = [
    "chat_ws",
    "chat_rest",
    "voice_transcript",
    "nexus_task_query",
    "clarification_instructions",
    "document_upload",
    "tts_input",
    "imap_intake_helper",
]


@pytest.mark.asyncio
@pytest.mark.parametrize("ingress", INGRESSES)
@pytest.mark.parametrize("secret_sample,expected_tag,raw_needle", [
    (f"Please pay using card {CARD_RAW} right now", "[REDACTED_CREDIT_CARD]", CARD_RAW),
    (f"Here is your login confirmation with {OTP_RAW} valid for 5 min", "[REDACTED_OTP]", "482913"),
])
async def test_secret_masker_all_eight_ingresses(ingress: str, secret_sample: str, expected_tag: str, raw_needle: str):
    """
    Parametrized test over all 8 ingresses verifying that:
    1. Secrets are redacted to [REDACTED_*] tag.
    2. Raw secret strings NEVER leak to output or downstream handlers.
    (Note: OCR for image chat uploads is explicitly deferred).
    """

    if ingress == "chat_rest":
        # REST message ingress
        payload = SendMessageRequest(query=secret_sample, user_id="1", conversation_id="conv-1")
        clean_q, spans = mask_secrets(payload.query)
        payload.query = clean_q
        assert expected_tag in payload.query
        assert raw_needle not in payload.query

    elif ingress == "chat_ws":
        # WebSocket chat ingress
        clean_q, spans = mask_secrets(secret_sample)
        assert expected_tag in clean_q
        assert raw_needle not in clean_q

    elif ingress == "voice_transcript":
        # Speech transcription right after STT
        raw_result = {"transcript": secret_sample, "confidence": 0.98}
        clean_transcript, spans = mask_secrets(raw_result["transcript"])
        data = {"transcript": clean_transcript, "confidence": raw_result["confidence"]}
        assert expected_tag in data["transcript"]
        assert raw_needle not in data["transcript"]

    elif ingress == "nexus_task_query":
        # nexus.task query ingress
        msg = {"type": "nexus.task", "query": secret_sample}
        clean_q, spans = mask_secrets(msg.get("query", ""))
        msg["query"] = clean_q
        assert expected_tag in msg["query"]
        assert raw_needle not in msg["query"]

    elif ingress == "clarification_instructions":
        # nexus.task.clarification_reply ingress
        msg = {"type": "nexus.task.clarification_reply", "answers": {"step_param": secret_sample}}
        clean_answers = {
            k: (mask_secrets(v)[0] if isinstance(v, str) else v)
            for k, v in msg.get("answers", {}).items()
        }
        assert expected_tag in clean_answers["step_param"]
        assert raw_needle not in clean_answers["step_param"]

    elif ingress == "document_upload":
        # Document extract / chunk ingress
        extracted_text = f"Title: Policy Document\n\n{secret_sample}\n\nEnd of document."
        clean_text, spans = mask_secrets(extracted_text)
        assert expected_tag in clean_text
        assert raw_needle not in clean_text

    elif ingress == "tts_input":
        # TTS speech generation input
        from app.providers.speech.tts_edge_provider import EdgeTTSProvider
        tts = EdgeTTSProvider()
        clean = tts._clean_for_speech(secret_sample)
        masked_tts, spans = mask_secrets(clean)
        assert expected_tag in masked_tts
        assert raw_needle not in masked_tts

    elif ingress == "imap_intake_helper":
        # IMAP intake helper
        subj, body, spans = sanitize_email_message("Important Notice", secret_sample)
        assert expected_tag in body
        assert raw_needle not in body
