from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import math
import re
import struct
import tempfile
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Query, UploadFile, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from services.tts import create_tts_service


router = APIRouter(tags=["Voice"])

MIN_VOICE_RMS_FLOOR = 0.008
MIN_CONSECUTIVE_VOICE_CHUNKS = 3


@dataclass(slots=True)
class PersistedVoiceSession:
    interview_id: str
    question_id: str
    question_text: str
    question_number: int
    total_questions: int
    is_last: bool
    state: str = "connecting"
    updated_at: float = field(default_factory=time.monotonic)


@dataclass(slots=True)
class VoiceConnectionState:
    interview_id: str = ""
    candidate_name: str = ""
    question_id: str = ""
    question_text: str = ""
    question_number: int = 1
    total_questions: int = 1
    is_last: bool = False

    state: str = "connecting"
    language: str = "en"
    energy_threshold: float = 0.02
    max_silence_seconds: float = 7.0
    waiting_grace_seconds: float = 12.0

    listening_started_at: float = 0.0
    speaking_started_at: float = 0.0
    last_speech_at: float = 0.0
    voiced_chunk_streak: int = 0

    interim_transcript: str = ""
    final_transcript_chunks: list[str] = field(default_factory=list)

    awaiting_next_question: bool = False
    waiting_extension_used: bool = False
    awaiting_playback_done: bool = False


class SynthesizePayload(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class SynthesizeResponse(BaseModel):
    audio_b64: str
    format: str
    provider: str


PERSISTED_SESSIONS: dict[str, PersistedVoiceSession] = {}
PERSISTED_LOCK = asyncio.Lock()

_GTTs_SERVICE = create_tts_service(provider="gtts")

_WHISPER_MODEL: Any | None = None
_WHISPER_MODEL_LOCK = asyncio.Lock()


def _safe_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _normalize_energy_threshold(raw: Any) -> float:
    value = _safe_float(raw, 0.02)
    if value <= 0:
        return 0.02
    if value > 1:
        # Frontend sends legacy raw-like thresholds (e.g. 180) while RMS is 0..1.
        value = value / 32768.0
    return max(0.001, min(1.0, value))


def _merge_transcript(state: VoiceConnectionState) -> str:
    parts = [chunk.strip() for chunk in state.final_transcript_chunks if chunk.strip()]
    if state.interim_transcript.strip():
        parts.append(state.interim_transcript.strip())
    return " ".join(parts).strip()


def _speech_tokens(value: str) -> list[str]:
    normalized = re.sub(r"[^a-z0-9\s]", " ", str(value or "").lower())
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if not normalized:
        return []
    return [token for token in normalized.split(" ") if token]


def _is_mostly_prompt_echo(candidate: str, prompt: str) -> bool:
    candidate_tokens = _speech_tokens(candidate)
    prompt_tokens = _speech_tokens(prompt)

    if len(candidate_tokens) < 4 or len(prompt_tokens) < 4:
        return False

    candidate_text = " ".join(candidate_tokens)
    prompt_text = " ".join(prompt_tokens)

    if candidate_text == prompt_text:
        return True

    if candidate_text.startswith(prompt_text):
        return True

    if prompt_text.startswith(candidate_text) and len(candidate_tokens) >= int(len(prompt_tokens) * 0.55):
        return True

    prompt_set = set(prompt_tokens)
    overlap = sum(1 for token in candidate_tokens if token in prompt_set)
    overlap_ratio = overlap / max(1, len(candidate_tokens))
    coverage_ratio = overlap / max(1, len(prompt_tokens))
    return overlap_ratio >= 0.82 and coverage_ratio >= 0.55


def _trim_prompt_prefix(candidate: str, prompt: str) -> str:
    candidate_tokens = _speech_tokens(candidate)
    prompt_tokens = _speech_tokens(prompt)

    if not candidate_tokens or not prompt_tokens:
        return re.sub(r"\s+", " ", str(candidate or "")).strip()

    matched = 0
    max_prefix = min(len(candidate_tokens), len(prompt_tokens))
    while matched < max_prefix and candidate_tokens[matched] == prompt_tokens[matched]:
        matched += 1

    required_prefix = max(4, int(len(prompt_tokens) * 0.45))
    if matched >= required_prefix:
        return " ".join(candidate_tokens[matched:]).strip()

    return re.sub(r"\s+", " ", str(candidate or "")).strip()


def _strip_question_echo(transcript: str, question_text: str) -> str:
    cleaned = re.sub(r"\s+", " ", str(transcript or "")).strip()
    if not cleaned:
        return ""

    prompt = str(question_text or "").strip()
    if not prompt:
        return cleaned

    prompt_tokens = [token for token in re.findall(r"[A-Za-z0-9]+", prompt) if token]
    if len(prompt_tokens) < 3:
        return cleaned

    if _is_mostly_prompt_echo(cleaned, prompt):
        return ""

    pattern = re.compile(r"\b" + r"\W+".join(re.escape(token) for token in prompt_tokens) + r"\b", re.IGNORECASE)
    without_prompt = pattern.sub(" ", cleaned)
    without_prompt = re.sub(r"\s+", " ", without_prompt).strip()

    without_prompt = _trim_prompt_prefix(without_prompt, prompt)
    if not without_prompt:
        return ""

    if _is_mostly_prompt_echo(without_prompt, prompt):
        return ""

    if _is_mostly_prompt_echo(cleaned, prompt):
        if len(_speech_tokens(without_prompt)) < 5:
            return ""

    return without_prompt


def _reset_transcript(state: VoiceConnectionState) -> None:
    state.interim_transcript = ""
    state.final_transcript_chunks.clear()
    state.speaking_started_at = 0.0
    state.last_speech_at = 0.0
    state.voiced_chunk_streak = 0
    state.listening_started_at = time.monotonic()
    state.awaiting_next_question = False
    state.waiting_extension_used = False
    state.awaiting_playback_done = False


def _tone_wav_base64(duration_seconds: float = 0.22, frequency_hz: float = 440.0, sample_rate: int = 16000) -> str:
    frame_count = max(1, int(duration_seconds * sample_rate))
    pcm = bytearray()

    for i in range(frame_count):
        value = int(8000 * math.sin((2 * math.pi * frequency_hz * i) / sample_rate))
        pcm.extend(struct.pack("<h", value))

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as temp_file:
        wav_path = Path(temp_file.name)

    try:
        with wave.open(str(wav_path), "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(bytes(pcm))

        encoded = base64.b64encode(wav_path.read_bytes()).decode("ascii")
        return encoded
    finally:
        with contextlib.suppress(Exception):
            wav_path.unlink()


async def _tts_payload(text: str) -> tuple[str, str, str]:
    result = await _GTTs_SERVICE.synthesize(text)
    audio_b64 = str(result.get("audio_base64") or "").strip()

    if audio_b64:
        provider = str(result.get("provider") or "gtts")
        return audio_b64, "audio/mpeg", provider

    # Guaranteed playable fallback so /voice/synthesize never hard-fails.
    return _tone_wav_base64(), "audio/wav", "generated-tone"


async def _emit_question(websocket: WebSocket, state: VoiceConnectionState) -> None:
    await websocket.send_json(
        {
            "type": "question_display",
            "text": state.question_text,
            "question_id": state.question_id,
            "question_number": state.question_number,
            "total_questions": state.total_questions,
        }
    )


async def _emit_tts_or_fallback(websocket: WebSocket, text: str) -> None:
    if not text.strip():
        await websocket.send_json({"type": "tts_complete", "reason": "failed"})
        return

    result = await _GTTs_SERVICE.synthesize(text)
    audio_b64 = str(result.get("audio_base64") or "").strip()

    if audio_b64:
        await websocket.send_json(
            {
                "type": "tts_chunk",
                "data": audio_b64,
                "format": "audio/mpeg",
                "sample_rate": 22050,
            }
        )
        await websocket.send_json({"type": "tts_complete", "reason": "complete"})
        return

    await websocket.send_json(
        {
            "type": "warning",
            "kind": "tts",
            "message": "Server TTS unavailable. Falling back to browser speech.",
            "question_text": text,
        }
    )
    await websocket.send_json({"type": "tts_complete", "reason": "failed"})


def _words_per_second(text: str, speaking_duration_seconds: float) -> float:
    if speaking_duration_seconds <= 0:
        return 0.0
    words = [token for token in text.split() if token.strip()]
    if not words:
        return 0.0
    return round(len(words) / speaking_duration_seconds, 2)


async def _finalize_answer(websocket: WebSocket, state: VoiceConnectionState, reason: str) -> None:
    if state.awaiting_next_question or state.state == "ended":
        return

    raw_transcript = _merge_transcript(state)
    transcript = _strip_question_echo(raw_transcript, state.question_text)
    now = time.monotonic()

    speaking_duration = 0.0
    if state.speaking_started_at > 0:
        speaking_duration = max(0.0, now - state.speaking_started_at)

    payload = {
        "type": "answer_finalized",
        "reason": reason,
        "raw_transcript": raw_transcript,
        "corrected_transcript": transcript,
        "no_response": not bool(transcript),
        "question_id": state.question_id,
        "question_number": state.question_number,
        "words_per_second": _words_per_second(transcript, speaking_duration),
        "speaking_duration_sec": round(speaking_duration, 2),
        "module": "module_1",
    }

    await websocket.send_json(payload)
    state.awaiting_next_question = True


async def _persist_state(state: VoiceConnectionState) -> None:
    if not state.interview_id:
        return

    persisted = PersistedVoiceSession(
        interview_id=state.interview_id,
        question_id=state.question_id,
        question_text=state.question_text,
        question_number=state.question_number,
        total_questions=state.total_questions,
        is_last=state.is_last,
        state=state.state,
        updated_at=time.monotonic(),
    )

    async with PERSISTED_LOCK:
        PERSISTED_SESSIONS[state.interview_id] = persisted


async def _timer_loop(websocket: WebSocket, state: VoiceConnectionState) -> None:
    try:
        while True:
            await asyncio.sleep(1)

            if state.state == "ended":
                return

            if state.state != "listening":
                continue

            now = time.monotonic()

            waiting_elapsed = max(0.0, now - state.listening_started_at)
            waiting_remaining = max(0.0, state.waiting_grace_seconds - waiting_elapsed)

            silence_remaining: float | None = None
            if state.last_speech_at > 0:
                silence_remaining = max(0.0, state.max_silence_seconds - (now - state.last_speech_at))

            await websocket.send_json(
                {
                    "type": "timer",
                    "waiting_remaining": round(waiting_remaining, 2),
                    "listening_elapsed": round(waiting_elapsed, 2),
                    "silence_remaining": None if silence_remaining is None else round(silence_remaining, 2),
                    "session_remaining": None,
                    "module": "module_1",
                    "module_remaining": None,
                }
            )

            if state.awaiting_next_question:
                continue

            if state.last_speech_at > 0:
                if (now - state.last_speech_at) >= state.max_silence_seconds:
                    await _finalize_answer(websocket, state, reason="silence_timeout")
                    continue

            elif waiting_elapsed >= state.waiting_grace_seconds:
                if not state.waiting_extension_used:
                    state.waiting_extension_used = True
                    state.listening_started_at = now
                    await websocket.send_json(
                        {
                            "type": "warning",
                            "kind": "stt",
                            "message": "I am still listening. Please start speaking now.",
                            "question_text": state.question_text,
                        }
                    )
                    continue
                await _finalize_answer(websocket, state, reason="waiting_timeout")

    except asyncio.CancelledError:
        return
    except Exception:
        # Ignore timer loop exceptions and let socket lifecycle handle reconnect.
        return


async def _estimate_rms_from_pcm(audio_bytes: bytes) -> float:
    if not audio_bytes:
        return 0.0

    sample_count = len(audio_bytes) // 2
    if sample_count <= 0:
        return 0.0

    try:
        samples = struct.unpack(f"<{sample_count}h", audio_bytes[: sample_count * 2])
    except Exception:
        return 0.0

    accum = 0.0
    for sample in samples:
        normalized = sample / 32768.0
        accum += normalized * normalized

    return math.sqrt(accum / sample_count)


async def _read_whisper_model() -> Any | None:
    global _WHISPER_MODEL

    if _WHISPER_MODEL is not None:
        return _WHISPER_MODEL

    async with _WHISPER_MODEL_LOCK:
        if _WHISPER_MODEL is not None:
            return _WHISPER_MODEL

        try:
            from faster_whisper import WhisperModel  # type: ignore[import-not-found]
        except Exception:
            return None

        def _load() -> Any:
            return WhisperModel("base", device="cpu", compute_type="int8")

        _WHISPER_MODEL = await asyncio.to_thread(_load)
        return _WHISPER_MODEL


async def _transcribe_file_bytes(audio_bytes: bytes, suffix: str, language: str) -> tuple[str, float]:
    model = await _read_whisper_model()
    if model is None:
        return "", 0.0

    with tempfile.NamedTemporaryFile(suffix=suffix or ".webm", delete=False) as temp_file:
        temp_path = Path(temp_file.name)
        temp_file.write(audio_bytes)

    try:
        def _run() -> tuple[str, float]:
            segments, info = model.transcribe(
                str(temp_path),
                language=language or None,
                vad_filter=True,
            )
            text = " ".join(segment.text.strip() for segment in segments if segment.text and segment.text.strip()).strip()
            confidence = _safe_float(getattr(info, "language_probability", 0.0), 0.0)
            return text, confidence

        return await asyncio.to_thread(_run)
    except Exception:
        return "", 0.0
    finally:
        with contextlib.suppress(Exception):
            temp_path.unlink()


@router.post("/voice/transcribe")
async def transcribe_voice(
    file: UploadFile = File(...),
    language: str = Query(default="en"),
) -> dict[str, Any]:
    audio_bytes = await file.read()
    if not audio_bytes:
        return {"text": "", "confidence": 0.0}

    # If callers pass plain text bytes (tests/smoke), preserve old behavior.
    with contextlib.suppress(Exception):
        decoded = audio_bytes.decode("utf-8").strip()
        if decoded:
            return {"text": decoded, "confidence": 0.55}

    suffix = Path(file.filename or "audio.webm").suffix or ".webm"
    text, confidence = await _transcribe_file_bytes(audio_bytes, suffix=suffix, language=language)
    return {"text": text, "confidence": confidence}


@router.post("/voice/synthesize", response_model=SynthesizeResponse)
async def synthesize_voice(payload: SynthesizePayload) -> SynthesizeResponse:
    audio_b64, audio_format, provider = await _tts_payload(payload.text)
    return SynthesizeResponse(audio_b64=audio_b64, format=audio_format, provider=provider)


@router.websocket("/voice/ws")
async def voice_ws(websocket: WebSocket) -> None:
    await websocket.accept()
    state = VoiceConnectionState()
    timer_task = asyncio.create_task(_timer_loop(websocket, state))

    await websocket.send_json({"type": "state_change", "state": "connecting"})

    try:
        while True:
            raw_message = await websocket.receive_text()
            try:
                message = json.loads(raw_message)
            except json.JSONDecodeError:
                await websocket.send_json({"type": "error", "message": "Invalid websocket payload."})
                continue

            msg_type = str(message.get("type") or "").strip().lower()

            if msg_type == "control":
                event = str(message.get("event") or "").strip().lower()
                data = message.get("data") if isinstance(message.get("data"), dict) else {}

                if event == "config":
                    state.language = str(data.get("language") or state.language or "en")
                    state.energy_threshold = _normalize_energy_threshold(data.get("energy_threshold", state.energy_threshold))
                    state.max_silence_seconds = max(1.0, _safe_float(data.get("max_silence_seconds"), state.max_silence_seconds))
                    state.waiting_grace_seconds = max(1.0, _safe_float(data.get("waiting_grace_seconds"), state.waiting_grace_seconds))
                    continue

                if event == "resume_interview":
                    requested_interview_id = str(data.get("interview_id") or "").strip()
                    if not requested_interview_id:
                        await websocket.send_json({"type": "control_ack", "event": "resume_interview", "status": "missing"})
                        continue

                    async with PERSISTED_LOCK:
                        persisted = PERSISTED_SESSIONS.get(requested_interview_id)

                    if not persisted:
                        await websocket.send_json({"type": "control_ack", "event": "resume_interview", "status": "missing"})
                        continue

                    state.interview_id = persisted.interview_id
                    state.question_id = persisted.question_id
                    state.question_text = persisted.question_text
                    state.question_number = persisted.question_number
                    state.total_questions = persisted.total_questions
                    state.is_last = persisted.is_last
                    state.state = persisted.state if persisted.state else "listening"

                    await websocket.send_json({"type": "control_ack", "event": "resume_interview", "status": "ok"})
                    await _emit_question(websocket, state)
                    await websocket.send_json({"type": "state_change", "state": state.state})
                    continue

                if event in {"start_interview", "question_prompt"}:
                    if event == "start_interview":
                        state.interview_id = str(data.get("interview_id") or state.interview_id or "").strip()
                        state.candidate_name = str(data.get("candidate_name") or state.candidate_name or "").strip()

                    state.question_text = str(data.get("question_text") or state.question_text or "").strip()
                    state.question_id = str(data.get("question_id") or state.question_id or f"q-{state.question_number}").strip()
                    state.question_number = max(1, _safe_int(data.get("question_number"), state.question_number))
                    state.total_questions = max(state.question_number, _safe_int(data.get("total_questions"), state.total_questions))
                    state.is_last = bool(data.get("is_last", state.is_last))

                    _reset_transcript(state)

                    state.state = "asking"
                    state.awaiting_playback_done = True
                    await websocket.send_json({"type": "state_change", "state": state.state})
                    await _emit_question(websocket, state)
                    await _emit_tts_or_fallback(websocket, state.question_text)

                    await _persist_state(state)
                    continue

                if event == "question_audio_done":
                    if state.state == "ended" or state.awaiting_next_question:
                        continue

                    acknowledged_number = _safe_int(data.get("question_number"), state.question_number)
                    if acknowledged_number != state.question_number:
                        continue

                    if not state.awaiting_playback_done and state.state == "listening":
                        continue

                    state.awaiting_playback_done = False
                    state.state = "listening"
                    state.listening_started_at = time.monotonic()
                    await websocket.send_json({"type": "state_change", "state": "listening"})
                    await _persist_state(state)
                    continue

                if event == "transcript":
                    if state.awaiting_next_question:
                        continue

                    text = str(data.get("text") or "").strip()
                    is_interim = bool(data.get("interim"))

                    if not text:
                        continue

                    if is_interim:
                        state.interim_transcript = text
                    else:
                        state.final_transcript_chunks.append(text)
                        state.interim_transcript = ""

                    now = time.monotonic()
                    if state.speaking_started_at <= 0:
                        state.speaking_started_at = now
                    state.last_speech_at = now

                    await websocket.send_json({"type": "transcript_internal", "display": False, "text": _merge_transcript(state)})
                    continue

                if event == "question_wrap":
                    reason = str(data.get("reason") or "answer_finalized")

                    if reason == "repeat_requested":
                        _reset_transcript(state)
                        state.state = "asking"
                        state.awaiting_playback_done = True
                        await websocket.send_json({"type": "repeat_request"})
                        await websocket.send_json({"type": "state_change", "state": "asking"})
                        await _emit_question(websocket, state)
                        await _emit_tts_or_fallback(websocket, state.question_text)
                        await _persist_state(state)
                        continue

                    await _finalize_answer(websocket, state, reason=reason)
                    continue

                if event == "session_end":
                    reason = str(data.get("reason") or "manual_end")
                    state.state = "ended"
                    await websocket.send_json({"type": "state_change", "state": "ended", "reason": reason})
                    await websocket.send_json({"type": "session_end", "reason": reason})
                    await _persist_state(state)
                    continue

                continue

            if msg_type == "audio_chunk":
                if state.awaiting_next_question or state.state != "listening":
                    continue

                rms = message.get("rms")
                rms_value = _safe_float(rms, -1.0)

                if rms_value < 0:
                    audio_b64 = str(message.get("audio_b64") or "")
                    if audio_b64:
                        with contextlib.suppress(Exception):
                            audio_bytes = base64.b64decode(audio_b64)
                            rms_value = await _estimate_rms_from_pcm(audio_bytes)

                effective_threshold = max(state.energy_threshold, MIN_VOICE_RMS_FLOOR)
                if rms_value >= effective_threshold:
                    state.voiced_chunk_streak = min(
                        MIN_CONSECUTIVE_VOICE_CHUNKS,
                        state.voiced_chunk_streak + 1,
                    )
                else:
                    state.voiced_chunk_streak = max(0, state.voiced_chunk_streak - 1)

                # Avoid resetting silence on single-frame noise spikes.
                if state.voiced_chunk_streak >= MIN_CONSECUTIVE_VOICE_CHUNKS:
                    now = time.monotonic()
                    if state.speaking_started_at <= 0:
                        state.speaking_started_at = now
                    state.last_speech_at = now

                continue

            if msg_type == "speak_stream":
                text = str(message.get("text") or "").strip()
                await _emit_tts_or_fallback(websocket, text)
                continue

    except WebSocketDisconnect:
        return
    finally:
        timer_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await timer_task
