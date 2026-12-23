import os
import wave
from io import BytesIO
from types import SimpleNamespace

import numpy as np
import pytest

os.environ["DEBUG"] = "false"

from app.core.exceptions import NoSpeechDetectedError
from app.providers.speech.local_whisper_provider import LocalWhisperSTTProvider
from app.providers.speech.tts_kokoro_provider import KokoroTTSProvider


def test_local_whisper_transcribes_multilingual_audio():
    class Model:
        def transcribe(self, audio, **kwargs):
            assert audio.read() == b"audio"
            assert kwargs["task"] == "transcribe"
            return iter([SimpleNamespace(text="  नमस्ते"), SimpleNamespace(text="Jarvis")]), SimpleNamespace(language="hi")

    provider = LocalWhisperSTTProvider()
    provider._model = Model()

    assert provider._transcribe_sync(b"audio") == {
        "transcript": "नमस्ते Jarvis",
        "language": "hi",
    }


def test_local_whisper_recovers_from_low_confidence_misdetection():
    calls = []

    class Model:
        def transcribe(self, audio, **kwargs):
            assert audio.read() == b"short_audio"
            calls.append(kwargs.get("language"))
            if kwargs.get("language") is None:
                return iter([]), SimpleNamespace(language="nn", language_probability=0.26)
            return iter([SimpleNamespace(text="gaana kaunsa chal raha hai")]), SimpleNamespace(
                language="en", language_probability=0.91
            )

    provider = LocalWhisperSTTProvider()
    provider._model = Model()

    assert provider._transcribe_sync(b"short_audio") == {
        "transcript": "gaana kaunsa chal raha hai",
        "language": "en",
    }
    assert calls == [None, "hi"]  # unclear speech is taken as Hindi, not as Norwegian


@pytest.mark.asyncio
async def test_local_whisper_rejects_empty_audio():
    with pytest.raises(NoSpeechDetectedError):
        await LocalWhisperSTTProvider().transcribe(b"")


def test_kokoro_synthesizes_a_playable_wav_for_detected_language():
    class Pipeline:
        def __call__(self, text, *, voice):
            assert text == "नमस्ते"
            assert voice == "hm_omega"  # male Hindi voice (owner's choice)
            yield "नमस्ते", "phonemes", np.array([0.0, 0.5, -0.5], dtype=np.float32)

    provider = KokoroTTSProvider()
    selected_languages = []

    def get_pipeline(lang_code):
        selected_languages.append(lang_code)
        return Pipeline()

    provider._get_pipeline = get_pipeline

    output = provider._synthesize_sync("नमस्ते", "hi")
    assert selected_languages == ["h"]
    with wave.open(BytesIO(output), "rb") as wav:
        assert wav.getnchannels() == 1
        assert wav.getframerate() == provider.SAMPLE_RATE
        assert wav.getnframes() == 3
