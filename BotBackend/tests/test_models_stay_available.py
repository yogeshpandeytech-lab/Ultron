"""Why models stopped answering on 2026-12-20: voice downloads, piled-up recordings, a used-up daily quota."""
import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

from app.core.exceptions import ProviderError
from app.providers.llm import orchestrator as orch
from app.providers.llm.groq_query_provider import GroqQueryProvider
from app.providers.llm.ollama import OllamaLLM
from app.providers.speech import local_whisper_provider as lw
from app.providers.speech.supertonic_tts_provider import _speakable


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(lw, "_loaded", None)
    monkeypatch.setattr(orch, "_QUOTA_COOLDOWN", {})


def test_missing_voice_model_uses_one_on_disk_and_never_downloads(monkeypatch):
    monkeypatch.setattr(lw, "_path_on_disk", lambda size: "C:/models/small" if size == "small" else None)
    made = []

    def whisper(path, **_):
        made.append(path)
        return object()

    first = lw._shared_model(whisper, "large-v3-turbo", "cpu", "int8")
    assert made == ["C:/models/small"]
    assert lw._shared_model(whisper, "large-v3-turbo", "cpu", "int8") is first and len(made) == 1  # one copy in RAM


def test_changing_the_voice_model_frees_the_old_one(monkeypatch):
    monkeypatch.setattr(lw, "_path_on_disk", lambda size: size)
    lw._shared_model(lambda path, **_: path, "small", "cpu", "int8")
    assert lw._shared_model(lambda path, **_: path, "base", "cpu", "int8") == "base"
    assert lw._loaded[0][0] == "base"


def test_recording_that_timed_out_stops_and_frees_the_turn():
    read = []

    class Model:
        def transcribe(self, audio, **_):
            def segments():
                for n in range(200):
                    read.append(n)
                    time.sleep(0.02)
                    yield SimpleNamespace(text="x")

            return segments(), SimpleNamespace(language="en", language_probability=0.9)

    provider = lw.LocalWhisperSTTProvider()
    provider._model = Model()

    async def run():
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(provider.transcribe(b"a"), 0.15)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(provider.transcribe(b"b"), 0.15)

    asyncio.run(run())
    assert lw._turn_lock.acquire(timeout=2)
    lw._turn_lock.release()
    assert len(read) < 60


def test_used_up_daily_quota_is_not_asked_again(monkeypatch):
    provider = GroqQueryProvider(model_chain=["m"])
    calls = []

    async def call(*_):
        calls.append(1)
        raise ProviderError("transient:Error code: 429 - Rate limit reached on requests per day (RPD): Limit 100")

    monkeypatch.setattr(provider, "_call_model", call)
    for _ in range(3):
        with pytest.raises(ProviderError):
            asyncio.run(provider.generate("s", "u"))
    assert len(calls) == 1


def test_picture_model_leaves_memory_soon():
    llm = OllamaLLM()
    assert llm._keep_alive_for("qwen3-vl:8b") == "2m" and llm._keep_alive_for("llama3.2") == llm.keep_alive


def test_signs_the_voice_cannot_say_are_left_out():
    assert _speakable("1️⃣ Namaste 😀 नमस्ते, 25°C") == "1 Namaste  नमस्ते, 25°C"


@pytest.mark.parametrize("up, url, starts", [
    (False, "http://127.0.0.1:11434", 1), (True, "http://127.0.0.1:11434", 0), (False, "http://10.0.0.5:11434", 0),
])
def test_ollama_is_started_only_when_it_is_down_on_this_pc(monkeypatch, up, url, starts):
    from app.services import ollama_keeper as keeper

    started = []

    async def is_up(_):
        return up

    monkeypatch.setattr(keeper, "is_up", is_up)
    monkeypatch.setattr(keeper, "start", lambda: started.append(1) or True)
    monkeypatch.setattr(keeper.settings, "OLLAMA_WARMUP", True, raising=False)

    async def run():
        try:
            await asyncio.wait_for(keeper.keep_ollama_running(url), 0.1)
        except asyncio.TimeoutError:
            pass

    asyncio.run(run())
    assert len(started) == starts
