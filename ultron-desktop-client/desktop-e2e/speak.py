"""Make the spoken commands: `speak.py OUT_DIR name=sentence ...` (ULTRON's own local voice)."""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "BotBackend"))
from app.providers.speech.supertonic_tts_provider import get_supertonic_provider  # noqa: E402


async def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for pair in sys.argv[2:]:
        name, _, text = pair.partition("=")
        audio = await get_supertonic_provider("supertonic-3").generate_speech(text)
        (out / f"{name}.wav").write_bytes(audio)
        print(name, len(audio), audio[:4])


asyncio.run(main())
