"""
backend/telephony/stt.py

Local STT using OpenAI Whisper — no API key needed.
Drop-in replacement for DeepgramSTT. Same interface: connect() + send_audio() + disconnect().

Model sizes vs speed (all run on CPU):
  tiny   — fastest, ~60% accuracy on accented Hindi/Tamil
  base   — good balance, recommended for demo
  small  — better accuracy, ~2x slower than base
  medium — best multilingual accuracy, ~4x slower

Set WHISPER_MODEL=base in .env (default).
"""

from __future__ import annotations

import asyncio
import time
from typing import Callable, Awaitable, Optional

import numpy as np
import structlog
import whisper

from backend.config import settings

log = structlog.get_logger()

TranscriptCallback = Callable[[str, bool], Awaitable[None]]

# Whisper language codes
_WHISPER_LANG_MAP = {
    "en": "en",
    "hi": "hi",
    "ta": "ta",
}

# Audio config — Twilio sends mulaw 8kHz; we upsample to 16kHz for Whisper
_TWILIO_SAMPLE_RATE = 8000
_WHISPER_SAMPLE_RATE = 16000
_CHUNK_DURATION_SEC = 3       # accumulate this many seconds before transcribing
_SILENCE_THRESHOLD = 0.01     # RMS below this = silence
_SILENCE_CHUNKS_TO_FLUSH = 2  # flush after this many consecutive silent chunks


def _load_model() -> whisper.Whisper:
    model_name = getattr(settings, "whisper_model", "base")
    log.info("loading_whisper_model", model=model_name)
    return whisper.load_model(model_name)


# Load once at module level — avoids reloading per call
_model: Optional[whisper.Whisper] = None


def get_model() -> whisper.Whisper:
    global _model
    if _model is None:
        _model = _load_model()
    return _model


def _mulaw_to_pcm16(mulaw_bytes: bytes) -> np.ndarray:
    """
    Decode mulaw bytes to 16-bit PCM numpy array.
    Twilio Media Streams send mulaw-encoded audio.
    """
    import audioop
    pcm_bytes = audioop.ulaw2lin(mulaw_bytes, 2)  # 2 = 16-bit
    return np.frombuffer(pcm_bytes, dtype=np.int16)


def _upsample_8k_to_16k(samples: np.ndarray) -> np.ndarray:
    """Simple linear interpolation upsample from 8kHz to 16kHz."""
    return np.interp(
        np.linspace(0, len(samples), len(samples) * 2),
        np.arange(len(samples)),
        samples,
    ).astype(np.int16)


def _rms(samples: np.ndarray) -> float:
    if len(samples) == 0:
        return 0.0
    return float(np.sqrt(np.mean(samples.astype(np.float32) ** 2))) / 32768.0


class WhisperSTT:
    """
    Accumulates audio chunks and transcribes with Whisper.

    Because Whisper is not a streaming model, we buffer audio and
    transcribe every _CHUNK_DURATION_SEC seconds, or when silence is detected.
    This adds ~1–2s of latency vs Deepgram's 300ms — acceptable for a demo.
    """

    def __init__(self, language: str = "en"):
        self._language = language
        self._whisper_lang = _WHISPER_LANG_MAP.get(language, "en")
        self._callback: Optional[TranscriptCallback] = None
        self._buffer: list[np.ndarray] = []
        self._buffer_samples = 0
        self._chunk_samples = _CHUNK_DURATION_SEC * _WHISPER_SAMPLE_RATE
        self._silence_count = 0
        self._running = False

    async def connect(self, on_transcript: TranscriptCallback) -> None:
        self._callback = on_transcript
        self._running = True
        # Pre-load model so first transcription isn't slow
        get_model()
        log.info("whisper_stt_ready", language=self._language)

    async def send_audio(self, audio_bytes: bytes) -> None:
        """Called with each mulaw audio chunk from Twilio."""
        if not self._running or not audio_bytes:
            return

        # Decode mulaw → PCM16 → upsample to 16kHz
        pcm = _mulaw_to_pcm16(audio_bytes)
        pcm_16k = _upsample_8k_to_16k(pcm)

        chunk_rms = _rms(pcm_16k)
        is_silent = chunk_rms < _SILENCE_THRESHOLD

        self._buffer.append(pcm_16k)
        self._buffer_samples += len(pcm_16k)

        if is_silent:
            self._silence_count += 1
        else:
            self._silence_count = 0

        # Flush when buffer is full or silence detected after speech
        should_flush = (
            self._buffer_samples >= self._chunk_samples
            or (
                self._silence_count >= _SILENCE_CHUNKS_TO_FLUSH
                and self._buffer_samples > _WHISPER_SAMPLE_RATE // 2
            )
        )

        if should_flush:
            await self._flush()

    async def _flush(self) -> None:
        if not self._buffer or not self._callback:
            return

        audio = np.concatenate(self._buffer)
        self._buffer = []
        self._buffer_samples = 0
        self._silence_count = 0

        # Run Whisper in thread pool so we don't block the event loop
        loop = asyncio.get_event_loop()
        t0 = time.perf_counter()

        transcript = await loop.run_in_executor(None, self._transcribe, audio)

        elapsed = int((time.perf_counter() - t0) * 1000)
        log.info("whisper_transcribed", ms=elapsed, text=transcript[:80] if transcript else "")

        if transcript and transcript.strip():
            await self._callback(transcript.strip(), True)  # is_final=True

    def _transcribe(self, audio: np.ndarray) -> str:
        """Runs in a thread executor — blocking Whisper call."""
        try:
            # Whisper expects float32 normalised to [-1, 1]
            audio_f32 = audio.astype(np.float32) / 32768.0

            result = get_model().transcribe(
                audio_f32,
                language=self._whisper_lang,
                fp16=False,                    # CPU doesn't support fp16
                condition_on_previous_text=False,
                no_speech_threshold=0.4,
                logprob_threshold=-1.0,
            )
            return result.get("text", "").strip()
        except Exception as e:
            log.warning("whisper_transcribe_error", error=str(e))
            return ""

    async def disconnect(self) -> None:
        self._running = False
        # Flush any remaining buffered audio
        if self._buffer:
            await self._flush()
        log.info("whisper_stt_disconnected")


# ── Public alias ───────────────────────────────────────────────────────────
# twilio_handler.py imports DeepgramSTT — this alias means zero changes there.
DeepgramSTT = WhisperSTT
