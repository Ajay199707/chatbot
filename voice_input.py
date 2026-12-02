"""
Offline-capable Microphone Recording & Speech-to-Text (Whisper) for Desktop Companion.

Uses `sounddevice` for low-latency 16kHz mono capture and `faster-whisper` for
local English, Tamil, and multilingual transcription without external API keys.
"""

from __future__ import annotations

from dataclasses import dataclass
import threading
import time
from typing import Any, Callable, List, Optional

import numpy as np


SAMPLE_RATE = 16000
CHANNELS = 1


@dataclass
class TranscriptionResult:
    """Result of a voice recording + transcription pass."""

    text: str = ""
    language: str = ""
    duration_sec: float = 0.0
    error: str = ""


class WhisperTranscriber:
    """Thread-safe lazy loader and runner for faster-whisper models."""

    def __init__(self, model_size: str = "small") -> None:
        self._lock = threading.Lock()
        self._model: Any = None
        self._loaded_size: str = ""
        self._preferred_size = (model_size or "small").strip().lower()

    def _ensure_model(self, model_size: Optional[str] = None) -> Any:
        target = (model_size or self._preferred_size or "small").strip().lower()
        with self._lock:
            if self._model is not None and self._loaded_size == target:
                return self._model

            from faster_whisper import WhisperModel

            candidates = [target]
            if target != "tiny":
                candidates.append("tiny")

            last_err: Optional[Exception] = None
            for cand in candidates:
                for local_only in (True, False):
                    try:
                        model = WhisperModel(
                            cand,
                            device="cpu",
                            compute_type="int8",
                            local_files_only=local_only,
                        )
                        self._model = model
                        self._loaded_size = cand
                        return model
                    except Exception as exc:
                        last_err = exc
            raise RuntimeError(f"Could not load Whisper model ({target}): {last_err}")

    def transcribe_pcm16(
        self,
        audio_int16: np.ndarray,
        language: str = "auto",
        model_size: Optional[str] = None,
    ) -> TranscriptionResult:
        """Transcribe 16kHz mono int16 PCM numpy array into text."""
        if audio_int16 is None or len(audio_int16) < int(SAMPLE_RATE * 0.25):
            return TranscriptionResult(text="", duration_sec=0.0, error="Recording was too short.")

        duration = float(len(audio_int16)) / float(SAMPLE_RATE)
        audio_f32 = audio_int16.astype(np.float32) / 32768.0
        # Check if audio is basically silence
        rms = float(np.sqrt(np.mean(audio_f32 * audio_f32)))
        if rms < 0.002:
            return TranscriptionResult(text="", duration_sec=duration, error="No speech detected.")

        try:
            model = self._ensure_model(model_size=model_size)
            lang_arg = None if (not language or language == "auto") else language.strip().lower()
            segments, info = model.transcribe(
                audio_f32,
                language=lang_arg,
                beam_size=3,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 500},
            )
            parts = [seg.text.strip() for seg in segments if getattr(seg, "text", "").strip()]
            text = " ".join(parts).strip()
            detected_lang = str(getattr(info, "language", "") or "")
            if not text:
                return TranscriptionResult(
                    text="",
                    language=detected_lang,
                    duration_sec=duration,
                    error="Could not recognize any speech.",
                )
            return TranscriptionResult(
                text=text,
                language=detected_lang,
                duration_sec=duration,
            )
        except Exception as exc:
            return TranscriptionResult(text="", duration_sec=duration, error=str(exc))


class VoiceInputManager:
    """Manages non-blocking microphone recording with optional auto-silence stop."""

    def __init__(self, model_size: str = "small") -> None:
        self._lock = threading.Lock()
        self._stream: Any = None
        self._frames: List[np.ndarray] = []
        self._recording = False
        self._start_time = 0.0
        self._speech_detected = False
        self._last_speech_time = 0.0
        self._transcriber = WhisperTranscriber(model_size=model_size)
        self._session_id = 0

    def is_recording(self) -> bool:
        return self._recording

    def start_recording(
        self,
        on_level: Optional[Callable[[float], None]] = None,
        on_auto_stop: Optional[Callable[[], None]] = None,
        silence_timeout: float = 2.2,
        max_duration: float = 45.0,
    ) -> Optional[str]:
        """Start capturing microphone audio. Returns error string or None on success."""
        with self._lock:
            if self._recording:
                return None
            self._frames = []
            self._speech_detected = False
            now = time.monotonic()
            self._start_time = now
            self._last_speech_time = now
            self._session_id += 1
            my_session = self._session_id

        try:
            import sounddevice as sd
        except ImportError:
            return "sounddevice package is not installed."

        def _callback(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
            if not self._recording or self._session_id != my_session:
                return
            chunk = indata[:, 0].copy()
            with self._lock:
                self._frames.append(chunk)

            # Compute normalized RMS level for UI feedback and silence detection
            f32 = chunk.astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(f32 * f32)))
            now_cb = time.monotonic()
            if rms > 0.012:
                self._speech_detected = True
                self._last_speech_time = now_cb

            if on_level:
                try:
                    on_level(min(1.0, rms * 10.0))
                except Exception:
                    pass

            elapsed = now_cb - self._start_time
            if elapsed >= max_duration or (
                self._speech_detected and (now_cb - self._last_speech_time) >= silence_timeout
            ):
                if on_auto_stop:
                    try:
                        on_auto_stop()
                    except Exception:
                        pass

        try:
            stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                blocksize=1600,  # 100ms chunks
                callback=_callback,
            )
            stream.start()
            with self._lock:
                self._stream = stream
                self._recording = True
            return None
        except Exception as exc:
            return f"Microphone error: {exc}"

    def _stop_stream(self) -> np.ndarray:
        with self._lock:
            self._recording = False
            stream = self._stream
            self._stream = None
            frames = list(self._frames)
            self._frames = []

        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass

        if not frames:
            return np.zeros((0,), dtype=np.int16)
        return np.concatenate(frames, axis=0)

    def cancel(self) -> None:
        """Abort active recording without transcribing."""
        with self._lock:
            self._session_id += 1
        self._stop_stream()

    def stop_and_transcribe_async(
        self,
        language: str = "auto",
        model_size: str = "small",
        on_done: Optional[Callable[[TranscriptionResult], None]] = None,
    ) -> None:
        """Stop recording and run Whisper transcription on a background thread."""
        audio_pcm = self._stop_stream()

        def _worker() -> None:
            res = self._transcriber.transcribe_pcm16(
                audio_pcm,
                language=language,
                model_size=model_size,
            )
            if on_done:
                try:
                    on_done(res)
                except Exception:
                    pass

        threading.Thread(target=_worker, daemon=True).start()
