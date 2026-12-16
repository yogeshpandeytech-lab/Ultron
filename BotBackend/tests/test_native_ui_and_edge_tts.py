import pytest
from app.services.desktop.native_ui_agent import (
    native_ui_agent,
    PYAUTOGUI_AVAILABLE,
    UIAUTOMATION_AVAILABLE,
)
from app.providers.speech.tts_edge_provider import EdgeTTSProvider


@pytest.mark.skipif(
    not (UIAUTOMATION_AVAILABLE and PYAUTOGUI_AVAILABLE),
    reason="pyautogui and/or uiautomation not installed (optional desktop extra)",
)
def test_native_ui_agent_initialization():
    assert native_ui_agent.is_available() is True
    dims = native_ui_agent.get_screen_dimensions()
    assert "width" in dims and "height" in dims
    assert dims["width"] > 0 and dims["height"] > 0


@pytest.mark.skipif(
    not UIAUTOMATION_AVAILABLE,
    reason="uiautomation not installed (optional desktop extra)",
)
def test_native_ui_agent_active_window():
    info = native_ui_agent.get_active_window_info()
    assert isinstance(info, dict)
    assert "error" not in info or info.get("error") is None or "title" in info


@pytest.mark.asyncio
async def test_edge_tts_provider_speech_generation():
    pytest.importorskip("edge_tts")
    provider = EdgeTTSProvider()
    audio = await provider.generate_speech("System ready. All diagnostic checks passed.")
    assert isinstance(audio, (bytes, bytearray))
    assert len(audio) > 1000  # valid audio stream


@pytest.mark.asyncio
async def test_edge_tts_hindi_speech_generation():
    pytest.importorskip("edge_tts")
    provider = EdgeTTSProvider()
    audio = await provider.generate_speech("नमस्ते, नेक्सस प्रणाली सक्रिय है।")
    assert isinstance(audio, (bytes, bytearray))
    assert len(audio) > 1000

