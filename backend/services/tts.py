import asyncio
import base64
import tempfile
from pathlib import Path


class TTSService:
    async def synthesize(self, text: str) -> dict[str, str | None]:
        raise NotImplementedError


class TextOnlyTTSService(TTSService):
    async def synthesize(self, text: str) -> dict[str, str | None]:
        return {
            "provider": "text-only",
            "audio_base64": None,
            "text": text,
        }


class GTTSService(TTSService):
    async def synthesize(self, text: str) -> dict[str, str | None]:
        try:
            from gtts import gTTS  # Optional dependency
        except ImportError:
            return {
                "provider": "fallback-text",
                "audio_base64": None,
                "text": text,
            }

        temp_file = Path(tempfile.gettempdir()) / "interview_llama_tts.mp3"

        def _render() -> None:
            gTTS(text=text, lang="en").save(str(temp_file))

        await asyncio.to_thread(_render)
        audio_bytes = temp_file.read_bytes()
        encoded = base64.b64encode(audio_bytes).decode("ascii")

        return {
            "provider": "gtts",
            "audio_base64": encoded,
            "text": text,
        }


def create_tts_service(provider: str = "text") -> TTSService:
    if provider.lower() == "gtts":
        return GTTSService()
    return TextOnlyTTSService()
