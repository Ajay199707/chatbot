"""
Offline-capable Microphone Recording & Speech-to-Text (Whisper) for Desktop Companion.

Uses `sounddevice` for low-latency 16kHz mono capture and `faster-whisper` for
local English, Tamil, and multilingual transcription without external API keys.
"""

from __future__ import annotations

from dataclasses import dataclass
import queue
import re
import threading
import time
from typing import Any, Callable, List, Optional, Tuple

import numpy as np


SAMPLE_RATE = 16000
CHANNELS = 1


def _resolve_input_device(sd: Any) -> Optional[int]:
    """Return default input device index, or first available microphone if default is -1."""
    try:
        default_in = sd.default.device[0] if sd.default.device else -1
        if isinstance(default_in, int) and default_in >= 0:
            return default_in
    except Exception:
        pass
    try:
        devices = sd.query_devices()
        mic_candidates: List[int] = []
        any_candidates: List[int] = []
        for idx, dev in enumerate(devices):
            if int(dev.get("max_input_channels", 0) or 0) > 0:
                any_candidates.append(idx)
                name = str(dev.get("name", "")).lower()
                if "mic" in name or "headset" in name or "array" in name:
                    mic_candidates.append(idx)
        if mic_candidates:
            return mic_candidates[0]
        if any_candidates:
            return any_candidates[0]
    except Exception:
        pass
    return None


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
            try:
                segments, info = model.transcribe(
                    audio_f32,
                    language=lang_arg,
                    beam_size=3,
                    vad_filter=True,
                    vad_parameters={"min_silence_duration_ms": 500},
                )
            except Exception:
                segments, info = model.transcribe(
                    audio_f32,
                    language=lang_arg,
                    beam_size=3,
                    vad_filter=False,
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

        audio_q: "queue.Queue[np.ndarray]" = queue.Queue()

        def _callback(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
            try:
                audio_q.put_nowait(indata[:, 0].copy())
            except Exception:
                pass

        def _record_loop(stream_obj: Any) -> None:
            try:
                while self._recording and self._session_id == my_session:
                    try:
                        chunk = audio_q.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    if not self._recording or self._session_id != my_session:
                        break
                    with self._lock:
                        self._frames.append(chunk)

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
                        break
            finally:
                try:
                    stream_obj.stop()
                    stream_obj.close()
                except Exception:
                    pass

        try:
            dev_idx = _resolve_input_device(sd)
            stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                blocksize=1600,  # 100ms chunks
                device=dev_idx,
                callback=_callback,
            )
            stream.start()
            with self._lock:
                self._stream = stream
                self._recording = True
            threading.Thread(target=_record_loop, args=(stream,), daemon=True).start()
            return None
        except Exception as exc:
            return f"Microphone error: {exc}"

    def _stop_stream(self) -> np.ndarray:
        with self._lock:
            self._recording = False
            self._stream = None
            frames = list(self._frames)
            self._frames = []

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


def build_wake_phrases(character_name: str = "Lumi", custom_wake_word: str = "auto") -> List[str]:
    """Build normalized wake phrases for Alexa-style hands-free activation."""
    custom = (custom_wake_word or "").strip().lower()
    if custom and custom != "auto":
        phrases = [custom]
        if not custom.startswith("hey "):
            phrases.insert(0, f"hey {custom}")
        return phrases

    name = re.sub(r"[^a-z0-9\s]", "", (character_name or "lumi").lower()).strip()
    first_word = name.split()[0] if name else "lumi"
    phrases = [
        f"hey {name}",
        f"ok {name}",
        f"hi {name}",
        f"hey {first_word}",
        f"ok {first_word}",
        "hey alexa",
        "alexa",
    ]
    if first_word == "lumi":
        phrases.extend(["hey loomy", "hey louis", "hey roomie", "lumi"])
    elif first_word == "ben":
        phrases.extend(["hey ben 10", "ben 10", "hey ben"])
    else:
        phrases.append(first_word)
    # Deduplicate preserving order (longest first for clean stripping)
    seen: set[str] = set()
    unique: List[str] = []
    for p in sorted(phrases, key=len, reverse=True):
        if p and p not in seen:
            seen.add(p)
            unique.append(p)
    return unique


def extract_wake_command(text: str, wake_phrases: List[str]) -> Tuple[bool, str]:
    """Check if `text` contains any wake phrase. Returns (matched, remaining_command)."""
    raw = (text or "").strip()
    if not raw:
        return False, ""
    norm = re.sub(r"[^\w\s]", " ", raw.lower())
    norm = re.sub(r"\s+", " ", norm).strip()
    for phrase in sorted(wake_phrases, key=len, reverse=True):
        p_norm = re.sub(r"[^\w\s]", " ", phrase.lower()).strip()
        if not p_norm:
            continue
        pattern = r"\b" + re.escape(p_norm) + r"\b"
        m = re.search(pattern, norm)
        if m:
            # Strip the wake phrase from original text approximately from match end
            # Also try case-insensitive direct regex on raw text first
            raw_pat = r"(?i)\b" + r"[\s,\.\!\?\-]*".join(re.escape(w) for w in p_norm.split()) + r"[\s,\.\!\?\-]*"
            rm = re.search(raw_pat, raw)
            if rm:
                remainder = (raw[:rm.start()] + " " + raw[rm.end():]).lstrip(" ,.!?-").strip()
            else:
                remainder = norm[m.end():].strip()
            return True, remainder
    return False, ""


class WakeWordListener:
    """Low-CPU continuous background listener that triggers when a wake phrase is spoken."""

    def __init__(self, model_size: str = "tiny") -> None:
        self._lock = threading.Lock()
        self._running = False
        self._paused = False
        self._stream: Any = None
        self._transcriber = WhisperTranscriber(model_size=model_size)
        self._wake_phrases: List[str] = build_wake_phrases("Lumi")
        self._on_wake: Optional[Callable[[str], None]] = None
        self._on_error: Optional[Callable[[str], None]] = None

        self._speech_frames: List[np.ndarray] = []
        self._in_speech = False
        self._speech_start = 0.0
        self._last_voice = 0.0
        self._checking = False

    def is_running(self) -> bool:
        return self._running

    def is_paused(self) -> bool:
        return self._paused

    def set_wake_phrases(self, phrases: List[str]) -> None:
        with self._lock:
            self._wake_phrases = list(phrases) if phrases else build_wake_phrases("Lumi")

    def pause(self) -> None:
        with self._lock:
            self._paused = True
            self._speech_frames = []
            self._in_speech = False

    def resume(self) -> None:
        with self._lock:
            self._speech_frames = []
            self._in_speech = False
            self._paused = False

    def start(
        self,
        wake_phrases: List[str],
        on_wake: Callable[[str], None],
        on_error: Optional[Callable[[str], None]] = None,
    ) -> Optional[str]:
        with self._lock:
            if self._running:
                self._wake_phrases = list(wake_phrases)
                self._on_wake = on_wake
                return None
            self._wake_phrases = list(wake_phrases)
            self._on_wake = on_wake
            self._on_error = on_error
            self._paused = False
            self._speech_frames = []
            self._in_speech = False

        try:
            import sounddevice as sd
        except ImportError:
            return "sounddevice package is not installed."

        def _eval_utterance(pcm: np.ndarray) -> None:
            try:
                res = self._transcriber.transcribe_pcm16(pcm, language="auto", model_size="tiny")
                if res.text:
                    with self._lock:
                        phrases = list(self._wake_phrases)
                        cb = self._on_wake
                        paused = self._paused
                    if not paused:
                        matched, remainder = extract_wake_command(res.text, phrases)
                        if matched and cb:
                            cb(remainder)
            except Exception:
                pass
            finally:
                with self._lock:
                    self._checking = False

        audio_q: "queue.Queue[np.ndarray]" = queue.Queue()

        def _callback(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
            try:
                audio_q.put_nowait(indata[:, 0].copy())
            except Exception:
                pass

        def _listen_loop(stream_obj: Any) -> None:
            try:
                while self._running:
                    try:
                        chunk = audio_q.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    if not self._running or self._paused or self._checking:
                        continue
                    f32 = chunk.astype(np.float32) / 32768.0
                    rms = float(np.sqrt(np.mean(f32 * f32)))
                    now = time.monotonic()

                    if rms > 0.015:
                        if not self._in_speech:
                            self._in_speech = True
                            self._speech_start = now
                            self._speech_frames = []
                        self._last_voice = now
                        self._speech_frames.append(chunk)
                    elif self._in_speech:
                        self._speech_frames.append(chunk)
                        silence_dur = now - self._last_voice
                        total_dur = now - self._speech_start
                        if silence_dur >= 0.65 or total_dur >= 3.2:
                            pcm = np.concatenate(self._speech_frames, axis=0)
                            self._speech_frames = []
                            self._in_speech = False
                            if len(pcm) >= int(SAMPLE_RATE * 0.35):
                                self._checking = True
                                threading.Thread(target=_eval_utterance, args=(pcm,), daemon=True).start()
            finally:
                try:
                    stream_obj.stop()
                    stream_obj.close()
                except Exception:
                    pass

        try:
            dev_idx = _resolve_input_device(sd)
            stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                blocksize=1600,
                device=dev_idx,
                callback=_callback,
            )
            stream.start()
            with self._lock:
                self._stream = stream
                self._running = True
            threading.Thread(target=_listen_loop, args=(stream,), daemon=True).start()
            return None
        except Exception as exc:
            return f"Wake-word mic error: {exc}"

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._paused = False
            self._stream = None
            self._speech_frames = []
            self._in_speech = False
