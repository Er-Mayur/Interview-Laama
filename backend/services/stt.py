from dataclasses import dataclass


@dataclass(slots=True)
class TranscriptResult:
    text: str
    confidence: float = 0.0


class STTService:
    async def transcribe(self, audio_bytes: bytes) -> TranscriptResult:
        raise NotImplementedError


class PlaceholderWhisperSTTService(STTService):
    async def transcribe(self, audio_bytes: bytes) -> TranscriptResult:
        # The frontend can send transcript text directly for low-latency mode.
        # This placeholder keeps the architecture pluggable for Faster-Whisper.
        decoded = audio_bytes.decode("utf-8", errors="ignore").strip()
        return TranscriptResult(text=decoded, confidence=0.55 if decoded else 0.0)


class VoiceActivityDetector:
    def __init__(self, silence_threshold: float = 0.02, min_silence_ms: int = 1200, frame_ms: int = 30) -> None:
        self.silence_threshold = silence_threshold
        self.min_silence_ms = min_silence_ms
        self.frame_ms = frame_ms

    def has_end_of_speech(self, levels: list[float]) -> bool:
        if not levels:
            return False

        silent_frames = 0
        for level in reversed(levels):
            if level <= self.silence_threshold:
                silent_frames += 1
            else:
                break

        trailing_silence = silent_frames * self.frame_ms
        return trailing_silence >= self.min_silence_ms


def build_realtime_feedback(speech_rate_wpm: float, silence_ms: int) -> list[str]:
    tips: list[str] = []

    if speech_rate_wpm > 170:
        tips.append("You are speaking too fast. Slow down for clarity.")
    elif 1 <= speech_rate_wpm < 95:
        tips.append("Your pace is slow. Add more structure and confidence.")

    if silence_ms > 2500:
        tips.append("Long pause detected. Try using a concise STAR answer structure.")
    elif 1000 <= silence_ms <= 2500:
        tips.append("Good pause control. Keep answers organized around impact.")

    if not tips:
        tips.append("Solid pacing. Keep grounding answers in measurable outcomes.")

    return tips
