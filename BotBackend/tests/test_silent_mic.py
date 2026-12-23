"""A recording of pure silence means the mic is wrong or muted, and ULTRON says so."""
import io
import wave

from app.providers.speech.local_whisper_provider import _is_silent


def _wav(samples: list[int]) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"".join(s.to_bytes(2, "little", signed=True) for s in samples))
    return buf.getvalue()


def test_silence_is_spotted():
    assert _is_silent(_wav([0] * 16000))


def test_sound_is_not_silence():
    assert not _is_silent(_wav([8000 if i % 40 < 20 else -8000 for i in range(16000)]))


def test_unreadable_audio_is_not_called_silence():
    assert not _is_silent(b"not audio")
