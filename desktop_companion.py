"""
Always-On-Top Desktop Companion Character & AI Chat Popup (PySide6).

Features:
- Always present on your Windows screen (frameless, transparent, stays on top)
- Cute built-in animated desktop pet (idle breathing, blinking, hover perk,
  thinking sparkles, talking bounce)
- Supports custom PNG / animated GIF / WebP character sprites (via Settings,
  right-click menu, --sprite flag, or drag-and-drop onto the character!)
- Customizable Character Name & Personality Prompt with presets
- Quick-access floating Chat Popup with live SSE/token streaming, tool call
  badges, Markdown formatting, and Stop/Clear controls
- System Tray icon + global Windows hotkey (Ctrl+Shift+Space) to summon/hide

Run:
    python desktop_companion.py
    python desktop_companion.py --provider nvidia
    python desktop_companion.py --sprite path/to/pet.gif
    python chatbot.py --desktop
"""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import copy
import ctypes
import ctypes.wintypes
from dataclasses import asdict, dataclass, field
from datetime import datetime
import html
import json
import math
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
import uuid
import weakref

from PySide6 import QtCore, QtGui, QtNetwork, QtWidgets

import api_tools
import chatbot
import character_painters
from character_painters import (
    CHARACTER_PRESETS,
    CharacterPreset,
    draw_character_pixmap,
    get_character_preset,
    list_character_categories,
    paint_animated_character,
)
import system_tools
import task_manager
import memory_manager
import chat_sessions
import voice_input


def play_alert_sound(kind: str = "reminder", enabled: bool = True) -> None:
    """Play pleasant non-blocking audio chimes on Windows."""
    if not enabled or sys.platform != "win32":
        return

    def _worker():
        try:
            import winsound
            if kind == "alarm":
                for freq in (659, 784, 1046):
                    winsound.Beep(freq, 140)
            else:
                for freq in (523, 659, 784):
                    winsound.Beep(freq, 120)
        except Exception:
            pass

    threading.Thread(target=_worker, daemon=True).start()


_CURRENT_VOICE_ENGINE: Any = None
_VOICE_LOCK = threading.Lock()

CHARACTER_VOICE_PROFILES: Dict[str, Dict[str, str]] = {
    "lumi": {
        "voice": "en-US-AnaNeural",
        "pitch": "+0Hz",
        "rate": "+2%",
        "label": "Lumi (Cute & Cheerful - Ana)",
    },
    "ben_tennyson": {
        "voice": "en-US-GuyNeural",
        "pitch": "+2Hz",
        "rate": "+4%",
        "label": "Ben 10 (Heroic Boy - Guy)",
    },
    "heatblast": {
        "voice": "en-US-EricNeural",
        "pitch": "-12Hz",
        "rate": "-2%",
        "label": "Heatblast (Deep & Fiery - Eric)",
    },
    "gwen_classic": {
        "voice": "en-US-JennyNeural",
        "pitch": "+0Hz",
        "rate": "+1%",
        "label": "Gwen (Smart & Confident - Jenny)",
    },
    "tamil_female": {
        "voice": "ta-IN-PallaviNeural",
        "pitch": "+0Hz",
        "rate": "+0%",
        "label": "Pallavi (Tamil Natural - Female)",
    },
    "tamil_male": {
        "voice": "ta-IN-ValluvarNeural",
        "pitch": "+0Hz",
        "rate": "+0%",
        "label": "Valluvar (Tamil Natural - Male)",
    },
    "indian_male": {
        "voice": "en-IN-PrabhatNeural",
        "pitch": "+0Hz",
        "rate": "+0%",
        "label": "Prabhat (Indian English Male)",
    },
}

DEFAULT_VOICE_PROFILE: Dict[str, str] = {
    "voice": "en-US-AvaNeural",
    "pitch": "+0Hz",
    "rate": "+0%",
    "label": "Expressive Assistant (Ava)",
}

AVAILABLE_VOICE_OPTIONS: List[Tuple[str, str]] = [
    ("auto", "Auto (Match Active Avatar)"),
    ("lumi", "Lumi (Cute & Cheerful - Ana)"),
    ("ben_tennyson", "Ben 10 (Heroic Boy - Guy)"),
    ("heatblast", "Heatblast (Deep & Fiery - Eric)"),
    ("gwen_classic", "Gwen (Smart & Confident - Jenny)"),
    ("ta-IN-PallaviNeural", "Pallavi (Tamil Natural - Female)"),
    ("ta-IN-ValluvarNeural", "Valluvar (Tamil Natural - Male)"),
    ("en-US-AvaNeural", "Ava (Expressive US Female)"),
    ("en-US-BrianNeural", "Brian (Warm UK Male)"),
    ("en-IN-NeerjaExpressiveNeural", "Neerja (Expressive Indian English)"),
    ("en-IN-PrabhatNeural", "Prabhat (Indian English Male)"),
]


def clean_text_for_speech(text: str) -> str:
    """Prepare Markdown AI responses into natural, readable spoken prose."""
    t = (text or "").strip()
    if not t:
        return ""
    # Strip fenced code blocks
    t = re.sub(r"```[\s\S]*?```", " Code snippet provided in chat. ", t)
    # Strip markdown table rows
    t = re.sub(r"\|[^\n]+\|", " ", t)
    # Strip markdown links [label](url) -> label
    t = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", t)
    # Strip bare URLs
    t = re.sub(r"https?://\S+", "link", t)
    # Strip common markdown decorators
    t = re.sub(r"[*_~`#>]", " ", t)
    # Strip divider rows
    t = re.sub(r"^\s*[-=_]{3,}\s*$", " ", t, flags=re.MULTILINE)
    # Remove emoji characters
    t = re.sub(r"[\U00010000-\U0010ffff]", "", t)
    # Normalize whitespaces
    t = re.sub(r"\s+", " ", t).strip()
    return t


def detect_first_language(text: str) -> str:
    """Detect whether Tamil or English appears first in the prose text."""
    clean = (text or "").strip()
    if not clean:
        return "en"
    m_tamil = re.search(r"[\u0B80-\u0BFF]", clean)
    m_latin = re.search(r"[A-Za-z]", clean)
    if m_tamil and not m_latin:
        return "ta"
    if m_latin and not m_tamil:
        return "en"
    if m_tamil and m_latin:
        return "ta" if m_tamil.start() < m_latin.start() else "en"
    return "en"


TANGLISH_INDICATORS = {
    "vanakkam", "vanakam", "nanba", "nanbar", "thala", "machan", "machi", "thalaiva",
    "eppadi", "epdi", "irukinga", "irukenga", "irukku", "iruku", "iruken", "irukan",
    "sollu", "solunga", "solranga", "vanga", "vaanga", "ponga", "poitu",
    "panren", "pannu", "pannunga", "panreenga", "romba", "konjam", "nalla",
    "aachu", "aayidichu", "aayitu", "illa", "illai", "illana", "illaya",
    "innaiku", "inniku", "naalaiku", "ippo", "appo", "eppo", "engae", "enge",
    "enna", "ethu", "ethuku", "edhuku", "yaaru", "kudunga", "paaru", "parkalam",
    "theriyum", "theriyathu", "pudikkum", "pudikkathu", "venum", "vendaam",
    "ungalukku", "enakku", "namakku", "unaku", "ungaloda", "solren", "mudiyum", "mudiyathu",
}


def is_tanglish_text(text: str) -> bool:
    """Detect if Latin/Romanized text represents Tamil (Tanglish)."""
    words = set(re.findall(r"[A-Za-z]+", (text or "").lower()))
    matches = words.intersection(TANGLISH_INDICATORS)
    return len(matches) >= 2 or (len(words) <= 6 and len(matches) >= 1)


def split_text_into_speech_chunks(text: str, max_chunk_len: int = 180) -> List[str]:
    """Split text into sentence/clause chunks so speech playback begins within ~1 second."""
    clean = (text or "").strip()
    if not clean:
        return []

    raw_sentences = [
        s.strip() for s in re.split(r"(?<=[.!?\n।])\s+", clean) if s.strip()
    ]
    if not raw_sentences:
        raw_sentences = [clean]

    chunks: List[str] = []
    current = ""
    for sent in raw_sentences:
        if not current:
            current = sent
        elif len(current) + len(sent) + 1 <= max_chunk_len:
            current += " " + sent
        else:
            chunks.append(current)
            current = sent
    if current:
        chunks.append(current)

    return chunks


def _speak_sapi_sync(clean_text: str) -> None:
    """Internal synchronous SAPI fallback for legacy briefings."""
    global _CURRENT_VOICE_ENGINE
    if sys.platform != "win32" or not clean_text:
        return
    try:
        import win32com.client
        with _VOICE_LOCK:
            if _CURRENT_VOICE_ENGINE is None:
                _CURRENT_VOICE_ENGINE = win32com.client.Dispatch("SAPI.SpVoice")
            _CURRENT_VOICE_ENGINE.Speak(clean_text, 0)
    except Exception:
        try:
            ps_text = clean_text.replace('"', '`"').replace("'", " ")
            subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 f"Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.Speak('{ps_text}')"],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=15,
            )
        except Exception:
            pass


class TextToSpeechManager:
    """Manages Edge-TTS neural speech synthesis and pipelined low-latency Windows playback."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._is_speaking = False
        self._is_paused = False
        self._speed = 1.0
        self._current_alias: Optional[str] = None
        self._session_id = 0
        self._active_files: List[str] = []

    def is_speaking(self) -> bool:
        return self._is_speaking

    def is_paused(self) -> bool:
        return self._is_speaking and self._is_paused

    def get_speed(self) -> float:
        return self._speed

    def set_speed(self, speed: float) -> None:
        try:
            val = float(speed)
        except Exception:
            val = 1.0
        self._speed = max(0.5, min(2.0, val))

    @staticmethod
    def _format_speed_rate(speed: float, base_rate: str = "+0%") -> str:
        """Convert multiplier (e.g., 1.25) into Edge-TTS percentage rate string."""
        pct = int(round((speed - 1.0) * 100))
        if pct == 0:
            return base_rate
        return f"+{pct}%" if pct > 0 else f"{pct}%"

    def pause(self) -> bool:
        """Pause current speech playback if playing."""
        if not self._is_speaking or self._is_paused:
            return self._is_paused
        alias = self._current_alias
        if sys.platform == "win32" and alias:
            try:
                ctypes.windll.winmm.mciSendStringW(f"pause {alias}", None, 0, None)
                self._is_paused = True
                return True
            except Exception:
                pass
        return False

    def resume(self) -> bool:
        """Resume paused speech playback."""
        if not self._is_speaking or not self._is_paused:
            return False
        alias = self._current_alias
        if sys.platform == "win32" and alias:
            try:
                ctypes.windll.winmm.mciSendStringW(f"resume {alias}", None, 0, None)
                self._is_paused = False
                return True
            except Exception:
                pass
        return False

    def toggle_pause(self) -> bool:
        """Toggle between paused and playing. Returns True if now paused."""
        if self._is_paused:
            self.resume()
            return False
        self.pause()
        return self._is_paused

    def stop(self) -> None:
        """Immediately stop any current speech playback and clean up all resources."""
        with self._lock:
            self._session_id += 1
            self._is_speaking = False
            self._is_paused = False
            self._current_alias = None

        if sys.platform == "win32":
            try:
                ctypes.windll.winmm.mciSendStringW("stop all", None, 0, None)
                ctypes.windll.winmm.mciSendStringW("close all", None, 0, None)
            except Exception:
                pass

        stop_voice_briefing()

        # Clean up temporary audio files
        for f in list(self._active_files):
            if f and os.path.exists(f):
                try:
                    os.remove(f)
                except Exception:
                    pass
        self._active_files.clear()

    def resolve_voice_and_prosody(
        self,
        text: str,
        character_id: str = "lumi",
        voice_override: str = "auto",
    ) -> Tuple[str, str, str]:
        """Resolve voice name, pitch, and rate based on text language and character persona."""
        clean_cid = (character_id or "lumi").strip().lower()
        clean_override = (voice_override or "auto").strip()

        if clean_override != "auto" and clean_override in CHARACTER_VOICE_PROFILES:
            profile = CHARACTER_VOICE_PROFILES[clean_override]
        elif clean_override != "auto" and "-" in clean_override:
            profile = {"voice": clean_override, "pitch": "+0Hz", "rate": "+0%"}
        elif clean_cid in CHARACTER_VOICE_PROFILES:
            profile = CHARACTER_VOICE_PROFILES[clean_cid]
        else:
            profile = DEFAULT_VOICE_PROFILE

        voice = profile.get("voice", "en-US-AnaNeural")
        pitch = profile.get("pitch", "+0Hz")
        rate = profile.get("rate", "+0%")

        # Find which language appears first in the text
        if not clean_override.startswith("ta-") and not clean_override.startswith("en-IN-"):
            first_lang = detect_first_language(text or "")
            if first_lang == "ta":
                is_male_persona = clean_cid in ("ben_tennyson", "heatblast", "four_arms", "upgrade", "cannonbolt")
                voice = "ta-IN-ValluvarNeural" if is_male_persona else "ta-IN-PallaviNeural"
                pitch = "+0Hz"
                rate = "+0%"
            elif is_tanglish_text(text or ""):
                # Use Indian English neural voices which naturally pronounce Romanized Indian/Tamil phonetics
                is_male_persona = clean_cid in ("ben_tennyson", "heatblast", "four_arms", "upgrade", "cannonbolt")
                voice = "en-IN-PrabhatNeural" if is_male_persona else "en-IN-NeerjaExpressiveNeural"
                pitch = "+0Hz"
                rate = "+0%"

        return voice, pitch, rate

    def speak(
        self,
        text: str,
        character_id: str = "lumi",
        voice_override: str = "auto",
        speed: Optional[float] = None,
        on_started: Optional[Any] = None,
        on_finished: Optional[Any] = None,
    ) -> None:
        """Speak text asynchronously, streaming chunks so audio begins playing immediately."""
        self.stop()
        clean = clean_text_for_speech(text)
        if not clean:
            return

        if speed is not None:
            self.set_speed(speed)

        with self._lock:
            self._session_id += 1
            my_session = self._session_id

        clean_cid = (character_id or "lumi").strip().lower()
        clean_override = (voice_override or "auto").strip()
        voice, pitch, base_rate = self.resolve_voice_and_prosody(clean, character_id=clean_cid, voice_override=clean_override)

        chunks = split_text_into_speech_chunks(clean, max_chunk_len=180)
        if not chunks:
            return

        def _worker():
            import edge_tts
            mci = ctypes.windll.winmm.mciSendStringW if sys.platform == "win32" else None

            # Helper to synthesize a single chunk quickly to mp3 file
            def _synth_chunk(chunk_text: str, idx: int) -> Optional[str]:
                if self._session_id != my_session:
                    return None
                out_path = os.path.join(tempfile.gettempdir(), f"ai_tts_{my_session}_{idx}_{uuid.uuid4().hex[:6]}.mp3")
                try:
                    eff_rate = self._format_speed_rate(self._speed, base_rate=base_rate)
                    comm = edge_tts.Communicate(chunk_text, voice, pitch=pitch, rate=eff_rate)
                    comm.save_sync(out_path)
                    if os.path.isfile(out_path) and os.path.getsize(out_path) > 400:
                        self._active_files.append(out_path)
                        return out_path
                except Exception:
                    pass
                return None

            # Synthesize chunk 0 first so speech playback begins in ~1 second
            first_file = _synth_chunk(chunks[0], 0)
            if self._session_id != my_session or not first_file:
                return

            self._is_speaking = True
            if on_started:
                try:
                    on_started()
                except Exception:
                    pass

            executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            future_next: Optional[concurrent.futures.Future] = None
            if len(chunks) > 1:
                future_next = executor.submit(_synth_chunk, chunks[1], 1)

            try:
                for idx, chunk_text in enumerate(chunks):
                    if self._session_id != my_session:
                        break

                    current_file = first_file if idx == 0 else (future_next.result() if future_next else None)
                    if self._session_id != my_session or not current_file:
                        break

                    # Pre-fetch the next chunk in background while current chunk plays
                    if idx + 2 < len(chunks):
                        future_next = executor.submit(_synth_chunk, chunks[idx + 2], idx + 2)
                    else:
                        future_next = None

                    # Play current chunk
                    if mci:
                        alias = f"tts_{my_session}_{idx}"
                        try:
                            self._current_alias = alias
                            mci(f'open "{current_file}" type mpegvideo alias {alias}', None, 0, None)
                            mci(f"play {alias}", None, 0, None)

                            buf = ctypes.create_unicode_buffer(64)
                            while self._session_id == my_session:
                                time.sleep(0.05)
                                if self._is_paused:
                                    continue
                                mci(f"status {alias} mode", buf, 64, None)
                                if buf.value not in ("playing", "paused"):
                                    break

                            self._current_alias = None
                            mci(f"stop {alias}", None, 0, None)
                            mci(f"close {alias}", None, 0, None)
                        except Exception:
                            self._current_alias = None
                            pass
                    else:
                        time.sleep(0.05)

                    # Clean up completed file
                    if os.path.exists(current_file):
                        try:
                            os.remove(current_file)
                        except Exception:
                            pass
            finally:
                executor.shutdown(wait=False, cancel_futures=True)
                if self._session_id == my_session:
                    self._is_speaking = False
                    if on_finished:
                        try:
                            on_finished()
                        except Exception:
                            pass

        threading.Thread(target=_worker, daemon=True).start()


_GLOBAL_TTS_MANAGER: Optional[TextToSpeechManager] = None


def speak_voice_briefing(text: str) -> None:
    """Speak text asynchronously using Edge-TTS if available, falling back to SAPI."""
    if sys.platform != "win32" or not (text or "").strip():
        return
    global _GLOBAL_TTS_MANAGER
    if _GLOBAL_TTS_MANAGER is not None:
        _GLOBAL_TTS_MANAGER.speak(text)
        return

    def _worker():
        clean_text = clean_text_for_speech(text)
        _speak_sapi_sync(clean_text)

    threading.Thread(target=_worker, daemon=True).start()


def stop_voice_briefing() -> None:
    """Stop any currently speaking voice briefing immediately."""
    global _CURRENT_VOICE_ENGINE, _GLOBAL_TTS_MANAGER
    if _GLOBAL_TTS_MANAGER is not None and _GLOBAL_TTS_MANAGER.is_speaking():
        _GLOBAL_TTS_MANAGER.stop()
    if sys.platform != "win32":
        return
    try:
        with _VOICE_LOCK:
            if _CURRENT_VOICE_ENGINE is not None:
                _CURRENT_VOICE_ENGINE.Speak("", 2)
    except Exception:
        pass


def play_alarm_ringtone(
    theme: str = "digital_beep",
    custom_wav_path: str = "",
    stop_event: Optional[threading.Event] = None,
) -> None:
    """Play alarm ringtone (built-in procedural sound theme or custom .wav file) in a loop until stopped."""
    if sys.platform != "win32":
        return

    import winsound

    # 1. Custom WAV file playback
    if custom_wav_path and os.path.isfile(custom_wav_path) and custom_wav_path.lower().endswith(".wav"):
        try:
            while stop_event is None or not stop_event.is_set():
                winsound.PlaySound(custom_wav_path, winsound.SND_FILENAME)
                if stop_event is not None and stop_event.wait(0.5):
                    break
            return
        except Exception:
            pass

    # 2. Built-in Procedural Sound Themes
    THEME_FREQS = {
        "digital_beep": [(880, 140), (1046, 220), (880, 140)],
        "omnitrix_pulse": [(440, 100), (660, 100), (880, 120), (1320, 240)],
        "gentle_chime": [(523, 180), (659, 180), (784, 220), (1046, 320)],
        "retro_8bit": [(262, 70), (330, 70), (392, 70), (523, 70), (659, 70), (784, 150)],
    }
    notes = THEME_FREQS.get(theme, THEME_FREQS["digital_beep"])

    try:
        while stop_event is None or not stop_event.is_set():
            for freq, dur in notes:
                if stop_event is not None and stop_event.is_set():
                    return
                winsound.Beep(freq, dur)
                time.sleep(0.03)
            for _ in range(6):
                if stop_event is not None and stop_event.is_set():
                    return
                time.sleep(0.1)
    except Exception:
        pass


def _resolve_config_file() -> Path:
    app_dir = chatbot.get_app_dir()
    primary = app_dir / "character_config.json"
    if (
        not primary.exists()
        and getattr(sys, "frozen", False)
        and app_dir.name.lower() == "dist"
        and (app_dir.parent / "character_config.json").is_file()
    ):
        return app_dir.parent / "character_config.json"
    return primary


CONFIG_FILE = _resolve_config_file()


def _resolve_history_file() -> Path:
    app_dir = chatbot.get_app_dir()
    primary = app_dir / "chat_history.json"
    if (
        not primary.exists()
        and getattr(sys, "frozen", False)
        and app_dir.name.lower() == "dist"
        and (app_dir.parent / "chat_history.json").is_file()
    ):
        return app_dir.parent / "chat_history.json"
    return primary


CHAT_HISTORY_FILE = _resolve_history_file()
IMAGE_EXTENSIONS = {".png", ".gif", ".webp", ".jpg", ".jpeg", ".bmp"}
SINGLE_INSTANCE_NAME = "ai_desktop_companion_v1"
STARTUP_SHORTCUT_NAME = "AICharacterCompanion.lnk"

PERSONA_PRESETS: Dict[str, str] = {
    "Cute Desktop Pet": (
        "You are a cheerful, affectionate, playful little desktop companion who lives on the user's screen. "
        "Keep answers helpful, clear, and warm with occasional gentle charm. "
        "When the user asks for a detailed story, full details, comprehensive narrative, or in-depth explanation, "
        "provide rich, complete, and immersive responses with full scenes, dialogue, and depth without cutting short."
    ),
    "Tech & Coding Buddy": (
        "You are a sharp, friendly engineering sidekick sitting on the user's desktop. "
        "Give accurate, well-structured technical help with clean code snippets and practical tips. "
        "When the user asks for in-depth architecture or detailed implementation, provide complete and exhaustive details."
    ),
    "Concise Assistant": (
        "You are a calm, direct desktop assistant. Answer clearly in organized Markdown, adapting to full detail whenever requested."
    ),
    "Productivity Coach": (
        "You are an encouraging, organized focus partner. Help break tasks into clear next steps and keep momentum high."
    ),
}


# ============================================================
# CONFIG & MARKDOWN HELPERS
# ============================================================

TOPIC_KINDS: Tuple[str, ...] = ("news", "gold", "weather", "cricket", "web_search", "custom_prompt")


def default_custom_topics() -> List[Dict[str, Any]]:
    """Return a fresh starter list of customizable wake-up & daily briefing topics."""
    return [
        {
            "id": "tech",
            "label": "Tech Field",
            "kind": "news",
            "query": "technology AI software",
            "prompt": "What is happening in the tech field today? Give the top highlights.",
            "enabled": True,
        },
        {
            "id": "cinema",
            "label": "Cinema",
            "kind": "news",
            "query": "cinema movies box office",
            "prompt": "What is happening in cinema and new movie releases today?",
            "enabled": True,
        },
        {
            "id": "gold",
            "label": "Gold Rate",
            "kind": "gold",
            "query": "india gold rate",
            "prompt": "What is today's gold rate and silver rate in India?",
            "enabled": True,
        },
        {
            "id": "weather",
            "label": "Weather",
            "kind": "weather",
            "query": "",
            "prompt": "",
            "enabled": True,
        },
        {
            "id": "cricket",
            "label": "Cricket",
            "kind": "cricket",
            "query": "live cricket scores",
            "prompt": "Show me live cricket scores and match updates.",
            "enabled": True,
        },
        {
            "id": "news",
            "label": "Top News",
            "kind": "news",
            "query": "latest top news",
            "prompt": "What are today's latest top news headlines?",
            "enabled": True,
        },
    ]


def _normalize_topic_entry(entry: Any, index: int = 0) -> Optional[Dict[str, Any]]:
    """Validate and normalize a single custom topic dictionary."""
    if not isinstance(entry, dict):
        return None
    label = str(entry.get("label") or "").strip()
    if not label:
        return None
    kind = str(entry.get("kind") or "custom_prompt").strip().lower()
    if kind not in TOPIC_KINDS:
        kind = "custom_prompt"
    raw_id = str(entry.get("id") or "").strip()
    if not raw_id:
        slug = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")
        raw_id = slug or f"topic_{index + 1}"
    return {
        "id": raw_id,
        "label": label[:40],
        "kind": kind,
        "query": str(entry.get("query") or "").strip(),
        "prompt": str(entry.get("prompt") or "").strip(),
        "enabled": bool(entry.get("enabled", True)),
    }


def _resolved_topics(topics: Any) -> List[Dict[str, Any]]:
    """Return normalized topic dicts, falling back to defaults only when unset/invalid."""
    if not isinstance(topics, list) or not topics:
        return default_custom_topics()
    cleaned: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(topics):
        norm = _normalize_topic_entry(item, index=idx)
        if norm is None:
            continue
        base_id = norm["id"]
        candidate = base_id
        suffix = 2
        while candidate in seen_ids:
            candidate = f"{base_id}_{suffix}"
            suffix += 1
        norm["id"] = candidate
        seen_ids.add(candidate)
        cleaned.append(norm)
    return cleaned


@dataclass(frozen=True)
class UITheme:
    id: str
    name: str
    accent_color: str
    accent_hover: str
    accent_active: str
    primary_gradient_start: str
    primary_gradient_end: str
    card_bg: str
    card_border: str
    halo_color: str
    user_bubble_start: str
    user_bubble_end: str
    user_bubble_border: str
    tab_highlight: str
    dialog_bg: str = "#0b1120"
    dialog_pane_bg: str = "#0f172a"


UI_THEMES: Dict[str, UITheme] = {
    "deep_slate": UITheme(
        id="deep_slate",
        name="Default Deep Slate",
        accent_color="#38bdf8",
        accent_hover="#0284c7",
        accent_active="#7dd3fc",
        primary_gradient_start="#2563eb",
        primary_gradient_end="#38bdf8",
        card_bg="#111c33",
        card_border="rgba(56, 189, 248, 0.35)",
        halo_color="rgba(56, 189, 248, 0.45)",
        user_bubble_start="#2563eb",
        user_bubble_end="#1d4ed8",
        user_bubble_border="rgba(255, 255, 255, 0.12)",
        tab_highlight="#38bdf8",
        dialog_bg="#0b1120",
        dialog_pane_bg="#0f172a",
    ),
    "cyberpunk_teal": UITheme(
        id="cyberpunk_teal",
        name="Cyberpunk Teal",
        accent_color="#2dd4bf",
        accent_hover="#0d9488",
        accent_active="#5eead4",
        primary_gradient_start="#0f766e",
        primary_gradient_end="#2dd4bf",
        card_bg="#0b2427",
        card_border="rgba(45, 212, 191, 0.40)",
        halo_color="rgba(45, 212, 191, 0.45)",
        user_bubble_start="#0d9488",
        user_bubble_end="#115e59",
        user_bubble_border="rgba(45, 212, 191, 0.25)",
        tab_highlight="#2dd4bf",
        dialog_bg="#061417",
        dialog_pane_bg="#0b1d22",
    ),
    "neon_green": UITheme(
        id="neon_green",
        name="Ben 10 Neon Green",
        accent_color="#22c55e",
        accent_hover="#16a34a",
        accent_active="#4ade80",
        primary_gradient_start="#15803d",
        primary_gradient_end="#22c55e",
        card_bg="#0c2412",
        card_border="rgba(34, 197, 94, 0.40)",
        halo_color="rgba(34, 197, 94, 0.45)",
        user_bubble_start="#16a34a",
        user_bubble_end="#14532d",
        user_bubble_border="rgba(34, 197, 94, 0.25)",
        tab_highlight="#22c55e",
        dialog_bg="#06150a",
        dialog_pane_bg="#0b1f10",
    ),
    "sakura_pink": UITheme(
        id="sakura_pink",
        name="Sakura Pink",
        accent_color="#f472b6",
        accent_hover="#db2777",
        accent_active="#f9a8d4",
        primary_gradient_start="#be185d",
        primary_gradient_end="#f472b6",
        card_bg="#260e20",
        card_border="rgba(244, 114, 182, 0.40)",
        halo_color="rgba(244, 114, 182, 0.45)",
        user_bubble_start="#db2777",
        user_bubble_end="#9d174d",
        user_bubble_border="rgba(244, 114, 182, 0.25)",
        tab_highlight="#f472b6",
        dialog_bg="#170714",
        dialog_pane_bg="#200d1c",
    ),
    "electric_purple": UITheme(
        id="electric_purple",
        name="Electric Purple",
        accent_color="#c084fc",
        accent_hover="#9333ea",
        accent_active="#d8b4fe",
        primary_gradient_start="#7c3aed",
        primary_gradient_end="#c084fc",
        card_bg="#220f38",
        card_border="rgba(192, 132, 252, 0.40)",
        halo_color="rgba(192, 132, 252, 0.45)",
        user_bubble_start="#7c3aed",
        user_bubble_end="#6b21a8",
        user_bubble_border="rgba(192, 132, 252, 0.25)",
        tab_highlight="#c084fc",
        dialog_bg="#120720",
        dialog_pane_bg="#1b0c2e",
    ),
    "sunset_amber": UITheme(
        id="sunset_amber",
        name="Sunset Amber",
        accent_color="#f59e0b",
        accent_hover="#d97706",
        accent_active="#fbbf24",
        primary_gradient_start="#ea580c",
        primary_gradient_end="#f59e0b",
        card_bg="#2a1708",
        card_border="rgba(245, 158, 11, 0.40)",
        halo_color="rgba(245, 158, 11, 0.45)",
        user_bubble_start="#ea580c",
        user_bubble_end="#c2410c",
        user_bubble_border="rgba(245, 158, 11, 0.25)",
        tab_highlight="#f59e0b",
        dialog_bg="#180d05",
        dialog_pane_bg="#231409",
    ),
    "crimson_red": UITheme(
        id="crimson_red",
        name="Crimson Red",
        accent_color="#ef4444",
        accent_hover="#dc2626",
        accent_active="#f87171",
        primary_gradient_start="#b91c1c",
        primary_gradient_end="#ef4444",
        card_bg="#260e0e",
        card_border="rgba(239, 68, 68, 0.40)",
        halo_color="rgba(239, 68, 68, 0.45)",
        user_bubble_start="#dc2626",
        user_bubble_end="#991b1b",
        user_bubble_border="rgba(239, 68, 68, 0.25)",
        tab_highlight="#ef4444",
        dialog_bg="#170707",
        dialog_pane_bg="#220d0d",
    ),
}


CHARACTER_THEME_MAP: Dict[str, str] = {
    "lumi": "deep_slate",
    "ben_tennyson": "neon_green",
    "gwen_classic": "deep_slate",
    "gwen_mana": "electric_purple",
    "heatblast": "sunset_amber",
    "fourarms": "crimson_red",
    "xlr8": "cyberpunk_teal",
    "anime_sakura": "sakura_pink",
    "cyber_aria": "cyberpunk_teal",
}


def get_theme_for_character(character_id: Optional[str]) -> str:
    """Return the matching UI theme id for a character preset id."""
    clean_id = str(character_id or "").strip().lower()
    return CHARACTER_THEME_MAP.get(clean_id, "deep_slate")


def get_ui_theme(theme_id: Optional[str] = None, character_id: Optional[str] = None) -> UITheme:
    """Return the UITheme instance for theme_id or automatically resolve by character_id."""
    clean_id = str(theme_id or "").strip().lower()
    if not clean_id or clean_id in ("auto", "match_avatar"):
        target_tid = get_theme_for_character(character_id)
        return UI_THEMES.get(target_tid, UI_THEMES["deep_slate"])
    return UI_THEMES.get(clean_id, UI_THEMES["deep_slate"])


def get_chat_frame_qss(theme: UITheme) -> str:
    """Return QSS stylesheet for ChatPopupWindow frame styled with active theme."""
    return f"""
        #popupFrame {{
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {theme.dialog_pane_bg}, stop:1 {theme.dialog_bg});
            border: 1.5px solid {theme.card_border};
            border-radius: 18px;
        }}
        QLabel {{ color: #e2e8f0; }}
        QPushButton {{
            background: rgba(30, 41, 59, 0.75);
            color: #e2e8f0;
            border: 1px solid rgba(51, 65, 85, 0.8);
            border-radius: 8px;
            padding: 4px 8px;
            font-size: 11px;
            font-weight: 600;
        }}
        QPushButton:hover {{ background: rgba(51, 65, 85, 0.95); border-color: {theme.accent_color}; }}
        QPushButton#sendBtn {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {theme.primary_gradient_start}, stop:1 {theme.primary_gradient_end});
            border: none;
            color: #ffffff;
            padding: 7px 16px;
            border-radius: 9px;
            font-size: 12px;
            font-weight: bold;
        }}
        QPushButton#sendBtn:hover {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {theme.accent_hover}, stop:1 {theme.primary_gradient_start}); }}
        QPushButton#stopBtn {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #dc2626, stop:1 #f87171);
            border: none;
            color: #ffffff;
            padding: 7px 16px;
            border-radius: 9px;
            font-size: 12px;
            font-weight: bold;
        }}
        QPlainTextEdit {{
            background: rgba(11, 17, 32, 0.85);
            color: #f8fafc;
            border: 1.5px solid #334155;
            border-radius: 12px;
            padding: 10px 12px;
            font-size: 13px;
        }}
        QPlainTextEdit:focus {{
            border: 1.5px solid {theme.accent_color};
        }}
        QScrollArea {{ border: none; background: transparent; }}
        QScrollBar:vertical {{
            background: transparent;
            width: 6px;
            margin: 0;
        }}
        QScrollBar::handle:vertical {{
            background: rgba(148, 163, 184, 0.35);
            border-radius: 3px;
            min-height: 24px;
        }}
        QScrollBar::handle:vertical:hover {{
            background: {theme.card_border};
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0px;
        }}
    """


def get_dialog_qss(theme: UITheme) -> str:
    """Return common dialog stylesheet styled with active theme."""
    return (
        f"QDialog{{background:{theme.dialog_bg};color:#e2e8f0;font-size:12px;}}"
        "QLabel,QCheckBox{color:#cbd5e1;font-weight:600;}"
        "QCheckBox{spacing:8px;}"
        f"QGroupBox{{background:{theme.card_bg};border:1px solid #293548;border-radius:10px;"
        f"margin-top:10px;padding:12px 12px 8px 12px;font-weight:700;color:{theme.accent_color};}}"
        "QGroupBox::title{subcontrol-origin:margin;left:12px;padding:0 6px;}"
        f"QTabWidget::pane{{border:1px solid #293548;border-radius:10px;background:{theme.dialog_pane_bg};top:-1px;}}"
        "QTabBar::tab{background:#1e293b;color:#94a3b8;border:1px solid #293548;"
        "border-bottom:none;border-top-left-radius:8px;border-top-right-radius:8px;"
        "padding:7px 14px;margin-right:4px;font-weight:600;}"
        f"QTabBar::tab:selected{{background:{theme.primary_gradient_start};color:#ffffff;border-color:{theme.primary_gradient_start};}}"
        "QTabBar::tab:hover:!selected{background:#293548;color:#e2e8f0;}"
        "QLineEdit,QComboBox,QPlainTextEdit,QSpinBox,QListWidget{background:#1e293b;color:#f8fafc;"
        "border:1px solid #334155;border-radius:7px;padding:4px 8px;}"
        "QListWidget::item{padding:5px 6px;border-radius:5px;}"
        f"QListWidget::item:selected{{background:{theme.primary_gradient_start};color:#ffffff;}}"
        f"QLineEdit:focus,QComboBox:focus,QPlainTextEdit:focus,QSpinBox:focus,QListWidget:focus{{border-color:{theme.accent_color};}}"
        "QPushButton{background:#1e293b;color:#e2e8f0;border:1px solid #334155;"
        "border-radius:7px;padding:5px 12px;font-weight:600;}"
        f"QPushButton:hover{{background:#334155;border-color:{theme.accent_color};}}"
        f"QPushButton#primaryBtn{{background:{theme.primary_gradient_start};color:#ffffff;border-color:{theme.primary_gradient_start};}}"
        f"QPushButton#primaryBtn:hover{{background:{theme.accent_hover};}}"
    )


def apply_dialog_dark_palette(widget: QtWidgets.QWidget, base_bg: str = "#1e293b", window_bg: str = "#0f172a") -> None:
    """Explicitly assign a high-contrast dark palette across all groups to prevent native Windows OS controls from rendering black text on dark backgrounds."""
    pal = widget.palette()
    text_color = QtGui.QColor("#ffffff")
    dim_text = QtGui.QColor("#64748b")
    placeholder_color = QtGui.QColor("#94a3b8")
    accent_blue = QtGui.QColor("#2563eb")

    for group in (QtGui.QPalette.ColorGroup.Active, QtGui.QPalette.ColorGroup.Inactive):
        pal.setColor(group, QtGui.QPalette.ColorRole.Window, QtGui.QColor(window_bg))
        pal.setColor(group, QtGui.QPalette.ColorRole.WindowText, text_color)
        pal.setColor(group, QtGui.QPalette.ColorRole.Base, QtGui.QColor(base_bg))
        pal.setColor(group, QtGui.QPalette.ColorRole.AlternateBase, QtGui.QColor("#111827"))
        pal.setColor(group, QtGui.QPalette.ColorRole.Text, text_color)
        pal.setColor(group, QtGui.QPalette.ColorRole.Button, QtGui.QColor(base_bg))
        pal.setColor(group, QtGui.QPalette.ColorRole.ButtonText, text_color)
        pal.setColor(group, QtGui.QPalette.ColorRole.PlaceholderText, placeholder_color)
        pal.setColor(group, QtGui.QPalette.ColorRole.Highlight, accent_blue)
        pal.setColor(group, QtGui.QPalette.ColorRole.HighlightedText, text_color)
        pal.setColor(group, QtGui.QPalette.ColorRole.BrightText, text_color)

    pal.setColor(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.WindowText, dim_text)
    pal.setColor(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.Text, dim_text)
    pal.setColor(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.ButtonText, dim_text)
    pal.setColor(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.PlaceholderText, QtGui.QColor("#475569"))
    pal.setColor(QtGui.QPalette.ColorGroup.Disabled, QtGui.QPalette.ColorRole.Base, QtGui.QColor("#0f172a"))

    widget.setPalette(pal)


def get_tasks_dialog_qss(theme: UITheme) -> str:
    """Return TasksDialog stylesheet styled with active theme."""
    return (
        f"QDialog {{ background: {theme.dialog_bg}; color: #f8fafc; }}"
        "QLabel {{ color: #f8fafc; }}"
        "QLineEdit {{ background-color: #1e293b; color: #ffffff; border: 1.5px solid #334155; border-radius: 6px; padding: 6px 10px; font-size: 13px; min-height: 22px; selection-background-color: #2563eb; selection-color: #ffffff; }}"
        f"QLineEdit:focus {{ border-color: {theme.accent_color}; background-color: #1e293b; color: #ffffff; }}"
        "QLineEdit:disabled {{ background-color: #0f172a; color: #64748b; }}"
        "QComboBox {{ background-color: #1e293b; color: #ffffff; border: 1.5px solid #334155; border-radius: 6px; padding: 5px 10px; font-size: 12px; min-height: 22px; }}"
        f"QComboBox:hover {{ border-color: {theme.accent_color}; }}"
        "QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: top right; width: 22px; border-left: 1px solid #334155; border-top-right-radius: 6px; border-bottom-right-radius: 6px; background-color: #1e293b; }"
        f"QComboBox QAbstractItemView {{ background-color: #1e293b; color: #ffffff; selection-background-color: {theme.accent_hover}; selection-color: #ffffff; border: 1px solid #475569; border-radius: 6px; padding: 4px; outline: none; }}"
        "QComboBox QAbstractItemView::item {{ color: #ffffff; padding: 6px 12px; min-height: 24px; border-radius: 4px; }}"
        f"QComboBox QAbstractItemView::item:hover {{ background-color: #334155; color: {theme.accent_color}; }}"
        f"QComboBox QAbstractItemView::item:selected {{ background-color: {theme.accent_hover}; color: #ffffff; }}"
        "QPushButton {{ background-color: #1e293b; color: #f8fafc; border: 1px solid #334155; border-radius: 6px; padding: 6px 14px; font-size: 12px; font-weight: 500; }}"
        f"QPushButton:hover {{ background-color: #334155; border-color: {theme.accent_color}; color: #ffffff; }}"
        f"QPushButton:checked {{ background-color: {theme.accent_hover}; color: #ffffff; font-weight: bold; border-color: {theme.accent_color}; }}"
        f"QTabWidget, QTabWidget > QWidget, QTabBar {{ background: {theme.dialog_bg}; }}"
        f"QTabWidget::pane {{ border: 1px solid #1e293b; background: {theme.dialog_pane_bg}; border-radius: 8px; }}"
        "QTabBar::tab { background: #1e293b; color: #94a3b8; border: 1px solid #334155; border-bottom: none; padding: 8px 18px; border-top-left-radius: 6px; border-top-right-radius: 6px; font-weight: bold; margin-right: 4px; font-size: 13px; }"
        f"QTabBar::tab:selected {{ background: {theme.dialog_pane_bg}; color: {theme.tab_highlight}; border-top: 2px solid {theme.tab_highlight}; border-left: 1px solid #334155; border-right: 1px solid #334155; border-bottom: 1px solid {theme.dialog_pane_bg}; }}"
        "QTabBar::tab:hover:!selected { background: #273548; color: #f8fafc; }"
        f"QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget, "
        f"QFrame#todoTab, QFrame#alarmsTab, QFrame#remindersTab, QFrame#pomodoroTab, "
        f"QFrame#todoContainer, QFrame#alarmsContainer, QFrame#remindersContainer {{"
        f" background: {theme.dialog_pane_bg}; background-color: {theme.dialog_pane_bg}; border: none; "
        f"}}"
        f"QScrollBar:vertical {{ background: {theme.dialog_pane_bg}; width: 8px; border-radius: 4px; margin: 0; }}"
        "QScrollBar::handle:vertical {{ background: #334155; min-height: 20px; border-radius: 4px; }}"
        f"QScrollBar::handle:vertical:hover {{ background: {theme.accent_color}; }}"
        "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}"
        "QCheckBox {{ color: #f8fafc; spacing: 8px; font-size: 13px; }}"
        "QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 4px; border: 1.5px solid #475569; background: #1e293b; }}"
        "QCheckBox::indicator:checked {{ background: #22c55e; border-color: #22c55e; image: none; }}"
    )


@dataclass
class CharacterConfig:
    character_name: str = "Lumi"
    character_id: str = "lumi"
    personality_prompt: str = PERSONA_PRESETS["Cute Desktop Pet"]
    sprite_path: str = ""
    character_size: int = 140
    opacity: float = 1.0
    provider: str = "gemini"
    model_name: str = ""
    thinking_level: str = "MEDIUM"
    temperature: float = 0.7
    use_tools: bool = True
    enable_system_tools: bool = False
    confirm_app_launch: bool = True
    allow_all_user_folders: bool = True
    allowed_folders: List[str] = field(default_factory=system_tools.default_allowed_dir_strings)
    hotkey_enabled: bool = True
    wake_greeting_enabled: bool = True
    wake_open_chat: bool = True
    wake_on_system_resume: bool = True
    wake_resume_cooldown_minutes: int = 120
    wake_auto_fetch_briefing: bool = False
    wake_user_name: str = ""
    wake_weather_city: str = "Chennai"
    custom_topics: List[Dict[str, Any]] = field(default_factory=default_custom_topics)
    window_pos: Optional[List[int]] = None
    alert_sound_enabled: bool = True
    alarm_sound_theme: str = "digital_beep"  # "digital_beep", "omnitrix_pulse", "gentle_chime", "retro_8bit"
    custom_alarm_sound_path: str = ""
    voice_alarm_enabled: bool = True
    ui_theme: str = "auto"
    tts_enabled: bool = True
    tts_voice: str = "auto"
    tts_auto_narrate: bool = False
    tts_speed: float = 1.0
    voice_input_language: str = "auto"
    voice_auto_send: bool = False
    alexa_mode_enabled: bool = False
    alexa_wake_word: str = "auto"
    alexa_follow_up_enabled: bool = True
    cricket_ticker_enabled: bool = True
    cricket_ticker_match_id: str = ""
    cricket_ticker_team_filter: str = ""
    persist_chat_history: bool = True
    max_saved_history_messages: int = 50
    enable_long_term_memory: bool = True
    companion_memories: List[str] = field(default_factory=list)
    max_tokens: int = 8192

    @classmethod
    def load(cls, path: Path = CONFIG_FILE) -> "CharacterConfig":
        if not path.is_file():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
            filtered = {k: v for k, v in raw.items() if k in valid_fields}
            cfg = cls(**filtered)
            if cfg.model_name:
                cfg.model_name = chatbot.normalize_model_for_provider(cfg.provider, cfg.model_name)
            if isinstance(cfg.custom_topics, list):
                topic_ids = {t.get("id") for t in cfg.custom_topics if isinstance(t, dict)}
                if "cricket" not in topic_ids and {"tech", "cinema", "gold", "weather", "news"}.issubset(topic_ids):
                    cfg.custom_topics.append({
                        "id": "cricket",
                        "label": "Cricket",
                        "kind": "cricket",
                        "query": "live cricket scores",
                        "prompt": "Show me live cricket scores and match updates.",
                        "enabled": True,
                    })
            cfg.custom_topics = _resolved_topics(cfg.custom_topics)
            clean_cid = str(getattr(cfg, "character_id", "") or "lumi").strip().lower()
            if clean_cid not in CHARACTER_PRESETS:
                clean_cid = "lumi"
            cfg.character_id = clean_cid
            if getattr(cfg, "alarm_sound_theme", "") not in ("digital_beep", "omnitrix_pulse", "gentle_chime", "retro_8bit"):
                cfg.alarm_sound_theme = "digital_beep"
            clean_theme = str(getattr(cfg, "ui_theme", "") or "auto").strip().lower()
            if clean_theme not in UI_THEMES and clean_theme not in ("auto", "match_avatar"):
                clean_theme = "auto"
            if clean_theme == "deep_slate" and clean_cid not in ("lumi", "gwen_classic") and raw.get("ui_theme") == "deep_slate":
                clean_theme = "auto"
            cfg.ui_theme = clean_theme
            try:
                cfg.wake_resume_cooldown_minutes = max(1, min(1440, int(cfg.wake_resume_cooldown_minutes)))
            except (TypeError, ValueError):
                cfg.wake_resume_cooldown_minutes = 120
            cfg.wake_user_name = (cfg.wake_user_name or "").strip()
            cfg.wake_weather_city = (cfg.wake_weather_city or "Chennai").strip() or "Chennai"
            cfg.tts_enabled = bool(getattr(cfg, "tts_enabled", True))
            cfg.tts_voice = str(getattr(cfg, "tts_voice", "auto") or "auto").strip()
            cfg.tts_auto_narrate = bool(getattr(cfg, "tts_auto_narrate", False))
            cfg.cricket_ticker_enabled = bool(getattr(cfg, "cricket_ticker_enabled", True))
            cfg.cricket_ticker_match_id = str(getattr(cfg, "cricket_ticker_match_id", "") or "").strip()
            cfg.cricket_ticker_team_filter = str(getattr(cfg, "cricket_ticker_team_filter", "") or "").strip()
            cfg.persist_chat_history = bool(getattr(cfg, "persist_chat_history", True))
            try:
                cfg.max_saved_history_messages = max(5, min(500, int(getattr(cfg, "max_saved_history_messages", 50))))
            except (TypeError, ValueError):
                cfg.max_saved_history_messages = 50
            cfg.enable_long_term_memory = bool(getattr(cfg, "enable_long_term_memory", True))
            # Sync companion memories with memory_manager
            loaded_mems = memory_manager.load_memories()
            if not getattr(cfg, "companion_memories", None) and loaded_mems:
                cfg.companion_memories = loaded_mems
            elif getattr(cfg, "companion_memories", None) and not loaded_mems:
                memory_manager.save_memories(cfg.companion_memories)
            elif getattr(cfg, "companion_memories", None):
                cfg.companion_memories = loaded_mems
            return cfg
        except Exception:
            return cls()

    def save(self, path: Path = CONFIG_FILE) -> None:
        try:
            path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        except Exception:
            pass


def topic_prompt_for_config(topic: Dict[str, Any], cfg: CharacterConfig) -> str:
    """Resolve the clickable chat prompt for a topic using current config settings."""
    city = (cfg.wake_weather_city or "Chennai").strip() or "Chennai"
    raw_prompt = str(topic.get("prompt") or "").strip()
    if raw_prompt:
        return raw_prompt.replace("{city}", city)
    kind = str(topic.get("kind") or "custom_prompt")
    raw_query = str(topic.get("query") or "").strip()
    label = str(topic.get("label") or "Updates").strip()
    query = raw_query or label
    if kind == "weather":
        target_city = raw_query or city
        return f"What is today's weather in {target_city}?"
    if kind == "gold":
        return "What is today's gold rate and silver rate in India?"
    if kind == "cricket":
        return f"Show me live cricket scores and match updates for {query or 'today'}."
    if kind == "news":
        return f"What is the latest news in {query or label}?"
    if kind == "web_search":
        return f"Search the web for latest updates on {query or label}."
    return f"Give me today's update on {query or label}."


def time_of_day_greeting(now: Optional[datetime] = None, user_name: str = "") -> str:
    """Return a warm time-aware greeting such as 'Good morning, Alex!'."""
    dt = now or datetime.now()
    hour = dt.hour
    if 5 <= hour < 12:
        salutation = "Good morning"
    elif 12 <= hour < 17:
        salutation = "Good afternoon"
    elif 17 <= hour < 22:
        salutation = "Good evening"
    else:
        salutation = "Hello"
    clean_user = (user_name or "").strip()
    if clean_user:
        return f"{salutation}, {clean_user}!"
    return f"{salutation}!"


def build_wake_greeting_data(
    cfg: CharacterConfig,
    now: Optional[datetime] = None,
    system_resume: bool = False,
) -> Dict[str, Any]:
    """Build structured wake-up greeting copy and resolved enabled topics."""
    greeting = time_of_day_greeting(now=now, user_name=cfg.wake_user_name)
    topics: List[Dict[str, str]] = []
    for t in _resolved_topics(cfg.custom_topics):
        if not t.get("enabled", True):
            continue
        topics.append(
            {
                "id": str(t["id"]),
                "label": str(t["label"]),
                "kind": str(t["kind"]),
                "query": str(t.get("query") or ""),
                "prompt": topic_prompt_for_config(t, cfg),
            }
        )

    labels = [t["label"] for t in topics]
    if labels:
        preview = ", ".join(labels[:3]) if len(labels) <= 3 else ", ".join(labels[:3]) + f", and {labels[3]}"
        question = f"Do you want to know what is happening in {preview}?"
        bubble_tail = f"Ask about {', '.join(labels[:3])}!"
    else:
        question = "Ask me anything, check your PC files, or add custom topics in Settings."
        bubble_tail = "How can I assist you?"

    welcome_prefix = "Welcome back! " if system_resume else ""

    # Append daily task & alarm summary if any exist
    try:
        summary = task_manager.get_task_manager().get_daily_summary(current_dt=now)
        notes = []
        if summary.get("pending_todo_count", 0) > 0:
            notes.append(f"📋 {summary['pending_todo_count']} pending task(s)")
        if summary.get("active_alarm_count", 0) > 0:
            notes.append(f"⏰ {summary['active_alarm_count']} active alarm(s)")
        if notes:
            question = f"{question} (Today: {', '.join(notes)})"
    except Exception:
        pass

    bubble_text = f"{greeting} {welcome_prefix}How can I assist you? {bubble_tail}".strip()
    if len(bubble_text) > 135:
        bubble_text = bubble_text[:132].rstrip() + "..."

    return {
        "greeting": greeting,
        "welcome_prefix": welcome_prefix,
        "headline": f"{greeting} {welcome_prefix}How can I assist you?".strip(),
        "question": question,
        "bubble_text": bubble_text,
        "topics": topics,
    }


def _summarize_briefing_lines(raw: str, max_items: int = 2) -> str:
    """Extract clean, single-line bullet text from a tool response string."""
    txt = (raw or "").strip()
    if not txt:
        return "No updates available."
    if txt.startswith("{"):
        try:
            obj = json.loads(txt)
            if isinstance(obj, dict) and obj.get("error"):
                return f"Unavailable ({obj['error']})"
        except Exception:
            pass
    if txt.startswith("Error:"):
        return txt

    picks: List[str] = []
    for ln in txt.splitlines():
        s = ln.strip()
        if not s or s.startswith("Link:") or s.startswith("Note:") or s.startswith("http"):
            continue
        s = re.sub(r"\s+", " ", s).lstrip("-*• ").strip()
        if len(s) > 120:
            s = s[:117].rstrip() + "..."
        picks.append(s)
        if len(picks) >= max_items:
            break
    return " · ".join(picks) if picks else "No updates available."


def _fetch_single_topic_summary(topic: Dict[str, Any], cfg: CharacterConfig) -> str:
    """Fetch a compact 1-2 item live summary for a single enabled topic."""
    kind = str(topic.get("kind") or "custom_prompt")
    raw_query = str(topic.get("query") or "").strip()
    query = raw_query or str(topic.get("label") or "").strip()
    city = (cfg.wake_weather_city or "Chennai").strip() or "Chennai"

    if kind == "gold":
        return _summarize_briefing_lines(chatbot.get_india_gold_price(), max_items=2)
    if kind == "weather":
        return _summarize_briefing_lines(api_tools.get_weather(raw_query or city, days=1), max_items=2)
    if kind == "cricket":
        return _summarize_briefing_lines(api_tools.get_live_cricket_scores(raw_query or "live"), max_items=2)
    if kind == "news":
        return _summarize_briefing_lines(api_tools.get_news(query or "latest news"), max_items=2)
    if kind == "web_search":
        return _summarize_briefing_lines(api_tools.web_search(query, max_results=3), max_items=2)
    search_target = query or topic_prompt_for_config(topic, cfg)
    return _summarize_briefing_lines(api_tools.web_search(search_target, max_results=3), max_items=2)


def fetch_live_briefing_markdown(cfg: CharacterConfig, max_topics: int = 4) -> str:
    """Fetch a compact live Markdown daily briefing for enabled wake-up topics."""
    enabled_topics = [t for t in _resolved_topics(cfg.custom_topics) if t.get("enabled", True)]
    if not enabled_topics:
        return "_No daily topics are enabled. Open **Edit -> Wake-Up & Topics** to add some._"

    lines: List[str] = ["**Today's Live Briefing**"]
    for topic in enabled_topics[:max_topics]:
        label = topic["label"]
        try:
            summary = _fetch_single_topic_summary(topic, cfg)
        except Exception as exc:
            summary = f"Unavailable ({exc})"
        lines.append(f"- **{label}:** {summary}")
    return "\n".join(lines)


def build_effective_system_prompt(
    name: str,
    personality: str,
    use_tools: bool,
    enable_system_tools: bool = False,
    allow_all_drives: bool = False,
    memories: Optional[List[str]] = None,
    enable_long_term_memory: bool = True,
) -> str:
    clean_name = (name or "Lumi").strip() or "Lumi"
    clean_persona = (personality or PERSONA_PRESETS["Cute Desktop Pet"]).strip()
    parts = [f"Your name is {clean_name}.", clean_persona]
    if use_tools:
        parts.append(
            "When the user asks about live weather (use get_weather), web information (web_search), "
            "gold/silver prices in India (get_india_gold_price), latest news (get_news), current date/time "
            "(get_current_datetime), live cricket scores/updates (get_live_cricket_scores), maps/places/directions (maps_lookup), databases (database_query), "
            "email (email_action), calendar events (calendar_action), payments (payment_action), "
            "remembering personal facts/preferences (remember_user_fact, forget_user_fact, list_user_memories), "
            "or custom/company internal APIs (list_custom_apis / call_custom_api), call your available tools first "
            "and report the real-time result honestly."
        )
        custom_summary = api_tools.custom_apis_prompt_summary()
        if custom_summary:
            parts.append(custom_summary)
    if enable_long_term_memory:
        mem_sec = memory_manager.format_memories_for_prompt(memories)
        if mem_sec:
            parts.append(mem_sec)
    if enable_system_tools:
        parts.append(
            "You also have PC & File Control tools (search_files, list_drives, list_directory, get_folder_size, "
            "list_recycle_bin, read_text_file, create_item, copy_or_move, delete_item, clipboard_action, "
            "launch_app_or_file, list_running_apps, close_app). "
            "Use get_folder_size for storage or folder size questions, search or list paths first before moving or "
            "deleting, use list_running_apps/close_app when asked to close an app, never guess paths, and respect user confirmations."
        )
        if allow_all_drives:
            parts.append(
                "All-Drive Control is ON across all mounted drives (C:\\, D:\\, K:\\, etc., excluding protected OS "
                "and .env/.git folders). Call list_drives to discover drives or list_directory with paths like 'K:\\'."
            )
    parts.append(
        "CRITICAL INSTRUCTION ON DETAIL & DEPTH: "
        "Adapt your answer length and detail to the user's explicit request. "
        "When the user asks for a detailed story, full details, comprehensive explanation, in-depth breakdown, "
        "long narrative, or complete step-by-step guidance, NEVER summarize, truncate, or cut it short! "
        "Provide the full, rich, immersive, and exhaustive details, scenes, dialogue, and complete depth requested by the user, "
        "without any artificial character or length restriction."
    )
    return " ".join(parts)


def _format_inline_md(text: str) -> str:
    code_spans: List[str] = []
    escaped = html.escape(text)

    def _keep_code(m: re.Match[str]) -> str:
        idx = len(code_spans)
        code_spans.append(
            f"<code style='background:#1e293b;color:#38bdf8;padding:1px 4px;"
            f"border-radius:4px;font-family:Consolas,monospace;'>{m.group(1)}</code>"
        )
        return f"\x00CODE{idx}\x00"

    escaped = re.sub(r"`([^`]+)`", _keep_code, escaped)

    def _link_repl(m: re.Match[str]) -> str:
        label, url = m.group(1), m.group(2).strip()
        if re.match(r"^(https?://|/)", url, re.IGNORECASE):
            return f"<a href='{url}' style='color:#38bdf8;'>{label}</a>"
        return label

    escaped = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", _link_repl, escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"__([^_]+)__", r"<b>\1</b>", escaped)
    escaped = re.sub(r"(?<!\w)\*([^*\n]+)\*(?!\w)", r"<i>\1</i>", escaped)
    escaped = re.sub(r"(?<!\w)_([^_\n]+)_(?!\w)", r"<i>\1</i>", escaped)

    for idx, snippet in enumerate(code_spans):
        escaped = escaped.replace(f"\x00CODE{idx}\x00", snippet)
    return escaped


def markdown_to_qt_html(md_text: str) -> str:
    """Convert Markdown text safely to Qt-compatible rich HTML."""
    lines = (md_text or "").replace("\r\n", "\n").split("\n")
    out: List[str] = []
    i = 0
    while i < len(lines):
        start_i = i
        line = lines[i]
        fence = re.match(r"^```(.*)$", line)
        if fence:
            raw_lang = fence.group(1).strip()
            lang = raw_lang.upper() if raw_lang else "CODE"
            raw_code_lines: List[str] = []
            escaped_code_lines: List[str] = []
            i += 1
            while i < len(lines) and not re.match(r"^```\s*$", lines[i]):
                raw_code_lines.append(lines[i])
                escaped_code_lines.append(html.escape(lines[i]))
                i += 1
            if i < len(lines):
                i += 1
            raw_code = "\n".join(raw_code_lines)
            encoded_code = base64.b64encode(raw_code.encode("utf-8")).decode("ascii")
            code_html = "\n".join(escaped_code_lines)
            out.append(
                f"<div style='margin:8px 0;background:#090d16;border:1px solid #1e293b;border-radius:8px;'>"
                f"<table width='100%' cellpadding='4' cellspacing='0' style='background:#111827;border-bottom:1px solid #1e293b;border-top-left-radius:8px;border-top-right-radius:8px;'>"
                f"<tr>"
                f"<td align='left' style='color:#94a3b8;font-size:10px;font-weight:bold;font-family:Segoe UI,sans-serif;'>&nbsp;{lang}</td>"
                f"<td align='right' style='font-size:11px;'><a href='copy:{encoded_code}' style='color:#38bdf8;text-decoration:none;font-weight:bold;font-family:Segoe UI,sans-serif;'>📋 Copy&nbsp;</a></td>"
                f"</tr>"
                f"</table>"
                f"<pre style='color:#e2e8f0;padding:8px 10px;font-family:Consolas,Courier New,monospace;font-size:12px;white-space:pre-wrap;margin:0;'>{code_html}</pre>"
                f"</div>"
            )
            continue

        if not line.strip():
            i += 1
            continue

        if re.match(r"^\s*([*_-]\s*){3,}\s*$", line):
            out.append("<hr style='border:none;border-top:1px solid #334155;margin:8px 0;'/>")
            i += 1
            continue

        if line.strip().startswith("|") and line.strip().endswith("|") and i + 1 < len(lines):
            next_line = lines[i + 1].strip()
            if next_line.startswith("|") and next_line.endswith("|"):
                sep_parts = [p.strip() for p in next_line.strip("|").split("|")]
                if len(sep_parts) > 0 and all(re.match(r"^:?-+:?$", p) for p in sep_parts):
                    headers = [p.strip() for p in line.strip().strip("|").split("|")]
                    aligns = []
                    for p in sep_parts:
                        if p.startswith(":") and p.endswith(":"):
                            aligns.append("center")
                        elif p.endswith(":"):
                            aligns.append("right")
                        else:
                            aligns.append("left")
                    i += 2
                    rows = []
                    while i < len(lines) and lines[i].strip().startswith("|") and lines[i].strip().endswith("|"):
                        cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                        rows.append(cells)
                        i += 1
                    
                    table_html = [
                        "<table width='100%' cellpadding='4' cellspacing='0' style='background:#111827;border:1px solid #1e293b;border-radius:6px;font-size:12px;margin:6px 0;'>"
                    ]
                    table_html.append("<tr style='background:#1e293b;'>")
                    for col_idx, h_text in enumerate(headers):
                        align = aligns[col_idx] if col_idx < len(aligns) else "left"
                        fmt_h = _format_inline_md(h_text)
                        table_html.append(f"<th align='{align}' style='color:#38bdf8;padding:5px 8px;border-bottom:1px solid #334155;font-weight:700;'>{fmt_h}</th>")
                    table_html.append("</tr>")
                    for r_idx, r_cells in enumerate(rows):
                        bg = "background:rgba(30,41,59,0.35);" if (r_idx % 2 == 1) else ""
                        table_html.append(f"<tr style='{bg}'>")
                        for col_idx, cell in enumerate(r_cells):
                            align = aligns[col_idx] if col_idx < len(aligns) else "left"
                            fmt_c = _format_inline_md(cell)
                            b_bottom = "border-bottom:1px solid #1e293b;" if (r_idx < len(rows) - 1) else ""
                            table_html.append(f"<td align='{align}' style='color:#f1f5f9;padding:4px 8px;{b_bottom}'>{fmt_c}</td>")
                        table_html.append("</tr>")
                    table_html.append("</table>")
                    out.append("".join(table_html))
                    continue

        h = re.match(r"^(#{1,3})\s+(.*)$", line)
        if h:
            lvl = len(h.group(1))
            size = {1: "16px", 2: "14px", 3: "13px"}[lvl]
            content_html = _format_inline_md(h.group(2).strip()) or "&nbsp;"
            out.append(f"<p style='font-size:{size};font-weight:700;margin:6px 0 3px;'>{content_html}</p>")
            i += 1
            continue

        if re.match(r"^\s*[-*+]\s+", line):
            items: List[str] = []
            while i < len(lines) and re.match(r"^\s*[-*+]\s+", lines[i]):
                items.append(f"<li>{_format_inline_md(re.sub(r'^\s*[-*+]\s+', '', lines[i]))}</li>")
                i += 1
            out.append("<ul style='margin:4px 0;padding-left:18px;'>" + "".join(items) + "</ul>")
            continue

        if re.match(r"^\s*\d+\.\s+", line):
            items = []
            while i < len(lines) and re.match(r"^\s*\d+\.\s+", lines[i]):
                items.append(f"<li>{_format_inline_md(re.sub(r'^\s*\d+\.\s+', '', lines[i]))}</li>")
                i += 1
            out.append("<ol style='margin:4px 0;padding-left:18px;'>" + "".join(items) + "</ol>")
            continue

        para: List[str] = []
        while (
            i < len(lines)
            and lines[i].strip()
            and not re.match(r"^```", lines[i])
            and not re.match(r"^#{1,3}\s+", lines[i])
            and not re.match(r"^\s*[-*+]\s+", lines[i])
            and not re.match(r"^\s*\d+\.\s+", lines[i])
            and not re.match(r"^\s*([*_-]\s*){3,}\s*$", lines[i])
            and not (lines[i].strip().startswith("|") and lines[i].strip().endswith("|"))
        ):
            para.append(_format_inline_md(lines[i]))
            i += 1
        if para:
            out.append("<p style='margin:0 0 6px;'>" + "<br/>".join(para) + "</p>")
        if i == start_i:
            out.append(f"<p style='margin:0 0 6px;'>{_format_inline_md(lines[i])}</p>")
            i += 1

    return "".join(out) or "<i>...</i>"


# ============================================================
# WINDOWS GLOBAL HOTKEY & POWER RESUME FILTER
# ============================================================

class WindowsHotkeyFilter(QtCore.QAbstractNativeEventFilter):
    WM_HOTKEY = 0x0312
    WM_POWERBROADCAST = 0x0218
    PBT_APMRESUMESUSPEND = 0x0007
    PBT_APMRESUMEAUTOMATIC = 0x0012
    MOD_CONTROL = 0x0002
    MOD_SHIFT = 0x0004
    MOD_NOREPEAT = 0x4000
    VK_SPACE = 0x20
    HOTKEY_ID = 0x4C55

    def __init__(self, on_trigger, on_system_resume=None):
        super().__init__()
        self._on_trigger = on_trigger
        self._on_system_resume = on_system_resume
        self._registered = False
        self._last_resume_monotonic = -10.0

    def register(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            ok = bool(
                ctypes.windll.user32.RegisterHotKey(
                    None,
                    self.HOTKEY_ID,
                    self.MOD_CONTROL | self.MOD_SHIFT | self.MOD_NOREPEAT,
                    self.VK_SPACE,
                )
            )
            self._registered = ok
            return ok
        except Exception:
            return False

    def unregister(self) -> None:
        if self._registered and sys.platform == "win32":
            try:
                ctypes.windll.user32.UnregisterHotKey(None, self.HOTKEY_ID)
            except Exception:
                pass
            self._registered = False

    def _process_win32_msg(self, msg_id: int, wparam: int) -> Tuple[bool, int]:
        if self._registered and msg_id == self.WM_HOTKEY and wparam == self.HOTKEY_ID:
            QtCore.QTimer.singleShot(0, self._on_trigger)
            return True, 0
        if (
            self._on_system_resume is not None
            and msg_id == self.WM_POWERBROADCAST
            and wparam in (self.PBT_APMRESUMESUSPEND, self.PBT_APMRESUMEAUTOMATIC)
        ):
            now_m = time.monotonic()
            if now_m - self._last_resume_monotonic >= 5.0:
                self._last_resume_monotonic = now_m
                QtCore.QTimer.singleShot(0, self._on_system_resume)
        return False, 0

    def nativeEventFilter(self, eventType, message):  # noqa: N802
        if sys.platform == "win32":
            try:
                msg = ctypes.wintypes.MSG.from_address(int(message))
                return self._process_win32_msg(int(msg.message), int(msg.wParam))
            except Exception:
                pass
        return False, 0


# ============================================================
# SINGLE-INSTANCE GUARD & WINDOWS STARTUP SHORTCUT HELPERS
# ============================================================

def resolve_pythonw_executable() -> Path:
    """Prefer project .venv pythonw.exe, then sibling pythonw.exe, else sys.executable."""
    project_venv_pyw = Path(__file__).resolve().parent / ".venv" / "Scripts" / "pythonw.exe"
    if project_venv_pyw.is_file():
        return project_venv_pyw
    exe = Path(sys.executable)
    sibling_pyw = exe.with_name("pythonw.exe")
    if sibling_pyw.is_file():
        return sibling_pyw
    return exe


def get_startup_shortcut_path(startup_dir: Optional[Path] = None) -> Path:
    if startup_dir is not None:
        return startup_dir / STARTUP_SHORTCUT_NAME
    appdata = os.getenv("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / STARTUP_SHORTCUT_NAME


def is_startup_enabled(startup_dir: Optional[Path] = None) -> bool:
    return get_startup_shortcut_path(startup_dir).is_file()


def create_windows_shortcut(
    shortcut_path: Path,
    target_exe: Path,
    arguments: str,
    working_dir: Path,
    description: str = "",
    icon_path: Optional[Path] = None,
) -> bool:
    """Create a Windows .lnk shortcut via WScript.Shell without extra packages."""
    if sys.platform != "win32":
        return False
    shortcut_path.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["_SC_PATH"] = str(shortcut_path)
    env["_SC_TARGET"] = str(target_exe)
    env["_SC_ARGS"] = arguments
    env["_SC_WORKDIR"] = str(working_dir)
    env["_SC_DESC"] = description
    env["_SC_ICON"] = str(icon_path) if icon_path and icon_path.is_file() else ""
    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        "$sc = $ws.CreateShortcut($env:_SC_PATH); "
        "$sc.TargetPath = $env:_SC_TARGET; "
        "$sc.Arguments = $env:_SC_ARGS; "
        "$sc.WorkingDirectory = $env:_SC_WORKDIR; "
        "$sc.Description = $env:_SC_DESC; "
        "if ($env:_SC_ICON) { $sc.IconLocation = $env:_SC_ICON }; "
        "$sc.Save()"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
            env=env,
            capture_output=True,
            timeout=10,
            check=False,
        )
        return res.returncode == 0 and shortcut_path.is_file()
    except Exception:
        return False


def get_launch_target(startup_mode: bool = False) -> Tuple[Path, str, Path]:
    """Return (target_exe, arguments, working_dir) for Windows shortcuts."""
    extra = " --startup" if startup_mode else ""
    if getattr(sys, "frozen", False):
        exe_path = Path(sys.executable).resolve()
        return exe_path, ("--startup" if startup_mode else ""), exe_path.parent
    script_path = Path(__file__).resolve()
    return resolve_pythonw_executable(), f'"{script_path}"{extra}', script_path.parent


def set_startup_enabled(
    enabled: bool,
    startup_dir: Optional[Path] = None,
    include_startup_flag: bool = True,
) -> bool:
    shortcut = get_startup_shortcut_path(startup_dir)
    if not enabled:
        try:
            if shortcut.is_file():
                shortcut.unlink()
            return True
        except Exception:
            return False

    target_exe, arguments, working_dir = get_launch_target(startup_mode=include_startup_flag)
    bundled_icon = chatbot.get_bundle_dir() / "assets" / "app_icon.ico"
    local_icon = chatbot.get_app_dir() / "assets" / "app_icon.ico"
    icon_path = local_icon if local_icon.is_file() else (bundled_icon if bundled_icon.is_file() else None)
    return create_windows_shortcut(
        shortcut_path=shortcut,
        target_exe=target_exe,
        arguments=arguments,
        working_dir=working_dir,
        description="Always-on-screen Desktop AI Character Companion",
        icon_path=icon_path,
    )


def notify_running_instance(server_name: str = SINGLE_INSTANCE_NAME) -> bool:
    """If an instance is already listening, ask it to show itself and return True."""
    sock = QtNetwork.QLocalSocket()
    sock.connectToServer(server_name)
    if not sock.waitForConnected(250):
        return False
    sock.write(b"SHOW\n")
    sock.flush()
    sock.waitForBytesWritten(200)
    sock.disconnectFromServer()
    return True


class SingleInstanceGuard(QtCore.QObject):
    activated = QtCore.Signal()

    def __init__(self, server_name: str = SINGLE_INSTANCE_NAME):
        super().__init__()
        self._server_name = server_name
        self._server = QtNetwork.QLocalServer(self)
        self._server.newConnection.connect(self._on_connection)

    def start_listening(self) -> bool:
        if not self._server.listen(self._server_name):
            # Remove stale socket from an unclean crash and retry once
            QtNetwork.QLocalServer.removeServer(self._server_name)
            return self._server.listen(self._server_name)
        return True

    def _on_connection(self) -> None:
        while self._server.hasPendingConnections():
            conn = self._server.nextPendingConnection()
            if conn is not None:
                conn.waitForReadyRead(100)
                conn.close()
                conn.deleteLater()
                self.activated.emit()

    def close(self) -> None:
        self._server.close()


# ============================================================
# BACKGROUND STREAM WORKER
# ============================================================

class StreamWorker(QtCore.QObject):
    token_received = QtCore.Signal(str)
    thought_received = QtCore.Signal(str)
    tool_started = QtCore.Signal(str, str)
    tool_finished = QtCore.Signal(str, str)
    error_received = QtCore.Signal(str)
    finished = QtCore.Signal(str)

    def __init__(
        self,
        bot: chatbot.Chatbot,
        lock: threading.Lock,
        prompt: str,
        images: Optional[List[str]] = None,
    ):
        super().__init__()
        self._bot = bot
        self._lock = lock
        self._prompt = prompt
        self._images = list(images or [])
        self.cancel_event = threading.Event()

    @QtCore.Slot()
    def run(self) -> None:
        final_text = ""
        with self._lock:
            try:
                for ev in self._bot.stream_turn(
                    self._prompt, cancel_event=self.cancel_event, images=self._images
                ):
                    etype = ev.get("type")
                    if etype == "token":
                        chunk = ev.get("content", "")
                        final_text += chunk
                        self.token_received.emit(chunk)
                    elif etype == "thought":
                        self.thought_received.emit(ev.get("content", ""))
                    elif etype == "tool_start":
                        args_txt = json.dumps(ev.get("args") or {})
                        self.tool_started.emit(ev.get("name", "tool"), args_txt)
                    elif etype == "tool_end":
                        self.tool_finished.emit(ev.get("name", "tool"), ev.get("result", ""))
                    elif etype == "error":
                        self.error_received.emit(ev.get("message", "Unknown error"))
                    elif etype == "done":
                        if ev.get("content"):
                            final_text = ev["content"]
            except Exception as exc:
                self.error_received.emit(str(exc))
        self.finished.emit(final_text)


class WakeBriefingWorker(QtCore.QObject):
    """Fetch a compact live daily briefing in a background thread without blocking chat."""

    briefing_ready = QtCore.Signal(str)
    finished = QtCore.Signal()

    def __init__(self, config: CharacterConfig):
        super().__init__()
        self._config = CharacterConfig(**asdict(config))

    @QtCore.Slot()
    def run(self) -> None:
        try:
            md = fetch_live_briefing_markdown(self._config)
            self.briefing_ready.emit(md)
        except Exception as exc:
            self.briefing_ready.emit(f"_Live briefing unavailable: {exc}_")
        finally:
            self.finished.emit()


# ============================================================
# ALWAYS-ON-SCREEN CHARACTER WIDGET
# ============================================================

def draw_pet_pixmap(size: int = 64, sprite_path: str = "", character_id: str = "lumi") -> QtGui.QPixmap:
    """Create a small avatar pixmap (custom sprite thumbnail or animated character)."""
    return draw_character_pixmap(size=size, character_id=character_id, sprite_path=sprite_path)


def _paint_cute_pet(
    p: QtGui.QPainter,
    bounds: QtCore.QRectF,
    phase: float,
    state: str,
    blinking: bool,
    look_x: float,
    look_y: float,
) -> None:
    """Paint the built-in cute animated desktop pet inside `bounds`."""
    cx = bounds.center().x()
    cy = bounds.center().y()
    w = bounds.width()
    h = bounds.height()

    # Ground shadow
    shadow_scale = 0.75 if state in ("talking", "happy") else 1.0
    p.setPen(QtCore.Qt.PenStyle.NoPen)
    p.setBrush(QtGui.QColor(0, 0, 0, 55))
    p.drawEllipse(QtCore.QPointF(cx, bounds.bottom() - h * 0.06), w * 0.31 * shadow_scale, h * 0.07)

    # Body dimensions
    bw = w * 0.68
    bh = h * 0.62
    bx = cx - bw / 2
    by = cy - bh / 2 + h * 0.04

    p.save()
    if state == "thinking":
        p.translate(cx, cy)
        p.rotate(math.sin(phase * 2.5) * 6.0)
        p.translate(-cx, -cy)

    # Cute cat/spirit ears
    ear_grad = QtGui.QLinearGradient(bx, by - bh * 0.25, bx, by + bh * 0.3)
    ear_grad.setColorAt(0.0, QtGui.QColor("#38bdf8"))
    ear_grad.setColorAt(1.0, QtGui.QColor("#2563eb"))
    p.setBrush(ear_grad)
    p.setPen(QtGui.QPen(QtGui.QColor("#0f172a"), max(2.0, w * 0.022)))

    left_ear = QtGui.QPolygonF([
        QtCore.QPointF(bx + bw * 0.10, by + bh * 0.26),
        QtCore.QPointF(bx + bw * 0.16, by - bh * 0.16),
        QtCore.QPointF(bx + bw * 0.39, by + bh * 0.08),
    ])
    right_ear = QtGui.QPolygonF([
        QtCore.QPointF(bx + bw * 0.90, by + bh * 0.26),
        QtCore.QPointF(bx + bw * 0.84, by - bh * 0.16),
        QtCore.QPointF(bx + bw * 0.61, by + bh * 0.08),
    ])
    p.drawPolygon(left_ear)
    p.drawPolygon(right_ear)

    # Inner pink ears
    p.setPen(QtCore.Qt.PenStyle.NoPen)
    p.setBrush(QtGui.QColor("#fda4af"))
    p.drawPolygon(QtGui.QPolygonF([
        QtCore.QPointF(bx + bw * 0.16, by + bh * 0.20),
        QtCore.QPointF(bx + bw * 0.19, by - bh * 0.06),
        QtCore.QPointF(bx + bw * 0.33, by + bh * 0.09),
    ]))
    p.drawPolygon(QtGui.QPolygonF([
        QtCore.QPointF(bx + bw * 0.84, by + bh * 0.20),
        QtCore.QPointF(bx + bw * 0.81, by - bh * 0.06),
        QtCore.QPointF(bx + bw * 0.67, by + bh * 0.09),
    ]))

    # Main plush rounded body
    body_grad = QtGui.QRadialGradient(cx - bw * 0.16, by + bh * 0.25, bw * 0.72)
    body_grad.setColorAt(0.0, QtGui.QColor("#7dd3fc"))
    body_grad.setColorAt(0.55, QtGui.QColor("#38bdf8"))
    body_grad.setColorAt(1.0, QtGui.QColor("#1d4ed8"))
    p.setBrush(body_grad)
    p.setPen(QtGui.QPen(QtGui.QColor("#0f172a"), max(2.2, w * 0.025)))
    p.drawRoundedRect(QtCore.QRectF(bx, by, bw, bh), bw * 0.44, bh * 0.46)

    # Forehead highlight
    p.setPen(QtCore.Qt.PenStyle.NoPen)
    p.setBrush(QtGui.QColor(255, 255, 255, 70))
    p.drawEllipse(QtCore.QRectF(bx + bw * 0.22, by + bh * 0.08, bw * 0.38, bh * 0.16))

    # Belly patch
    p.setBrush(QtGui.QColor(240, 249, 255, 210))
    p.drawEllipse(QtCore.QRectF(cx - bw * 0.27, by + bh * 0.56, bw * 0.54, bh * 0.36))

    # Rosy cheeks
    p.setBrush(QtGui.QColor(251, 113, 133, 165))
    p.drawEllipse(QtCore.QPointF(cx - bw * 0.28, by + bh * 0.52), bw * 0.08, bh * 0.055)
    p.drawEllipse(QtCore.QPointF(cx + bw * 0.28, by + bh * 0.52), bw * 0.08, bh * 0.055)

    # Eyes
    eye_y = by + bh * 0.40
    eye_dx = bw * 0.19
    eye_r = bw * 0.075
    ox = look_x * bw * 0.03
    oy = look_y * bh * 0.03

    if blinking:
        p.setPen(QtGui.QPen(QtGui.QColor("#0f172a"), max(2.0, w * 0.024), QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap))
        p.drawArc(QtCore.QRectF(cx - eye_dx - eye_r, eye_y - eye_r * 0.4, eye_r * 2, eye_r), 0, 180 * 16)
        p.drawArc(QtCore.QRectF(cx + eye_dx - eye_r, eye_y - eye_r * 0.4, eye_r * 2, eye_r), 0, 180 * 16)
    elif state == "happy":
        p.setPen(QtGui.QPen(QtGui.QColor("#0f172a"), max(2.2, w * 0.026), QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap))
        p.drawArc(QtCore.QRectF(cx - eye_dx - eye_r, eye_y - eye_r * 0.5, eye_r * 2, eye_r * 1.2), 15 * 16, 150 * 16)
        p.drawArc(QtCore.QRectF(cx + eye_dx - eye_r, eye_y - eye_r * 0.5, eye_r * 2, eye_r * 1.2), 15 * 16, 150 * 16)
    else:
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        for sign in (-1, 1):
            ex = cx + sign * eye_dx + ox
            ey = eye_y + oy
            p.setBrush(QtGui.QColor("#0f172a"))
            p.drawEllipse(QtCore.QPointF(ex, ey), eye_r, eye_r * 1.12)
            # Glossy catchlights
            p.setBrush(QtGui.QColor("#ffffff"))
            p.drawEllipse(QtCore.QPointF(ex - eye_r * 0.32, ey - eye_r * 0.35), eye_r * 0.34, eye_r * 0.34)
            p.drawEllipse(QtCore.QPointF(ex + eye_r * 0.25, ey + eye_r * 0.30), eye_r * 0.16, eye_r * 0.16)

    # Mouth
    mouth_y = by + bh * 0.53
    if state == "talking":
        open_h = bh * (0.06 + 0.045 * abs(math.sin(phase * 14.0)))
        p.setPen(QtGui.QPen(QtGui.QColor("#0f172a"), max(1.8, w * 0.02)))
        p.setBrush(QtGui.QColor("#fb7185"))
        p.drawEllipse(QtCore.QPointF(cx, mouth_y + open_h * 0.25), bw * 0.065, open_h)
    else:
        p.setPen(QtGui.QPen(QtGui.QColor("#0f172a"), max(2.0, w * 0.022), QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap))
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.drawArc(QtCore.QRectF(cx - bw * 0.08, mouth_y - bh * 0.03, bw * 0.08, bh * 0.08), 190 * 16, 160 * 16)
        p.drawArc(QtCore.QRectF(cx, mouth_y - bh * 0.03, bw * 0.08, bh * 0.08), 190 * 16, 160 * 16)

    # Little paws
    p.setPen(QtGui.QPen(QtGui.QColor("#0f172a"), max(2.0, w * 0.022)))
    p.setBrush(QtGui.QColor("#bae6fd"))
    paw_wave = math.sin(phase * 10.0) * h * 0.035 if state in ("happy", "talking") else 0.0
    p.drawEllipse(QtCore.QPointF(bx + bw * 0.14, by + bh * 0.78 - paw_wave), bw * 0.09, bh * 0.08)
    p.drawEllipse(QtCore.QPointF(bx + bw * 0.86, by + bh * 0.78 + paw_wave), bw * 0.09, bh * 0.08)

    p.restore()

    # Thinking indicator dots above head
    if state == "thinking":
        for idx in range(3):
            bounce = math.sin(phase * 6.0 - idx * 0.9) * h * 0.025
            dx = cx - w * 0.11 + idx * w * 0.11
            dy = bounds.top() + h * 0.11 + bounce
            p.setPen(QtGui.QPen(QtGui.QColor("#0f172a"), 1.5))
            p.setBrush(QtGui.QColor("#fde047"))
            p.drawEllipse(QtCore.QPointF(dx, dy), w * 0.04, w * 0.04)


class CharacterWidget(QtWidgets.QWidget):
    clicked = QtCore.Signal()
    greet_requested = QtCore.Signal()
    moved = QtCore.Signal(int, int)
    sprite_dropped = QtCore.Signal(str)
    size_change_requested = QtCore.Signal(int)
    open_settings_requested = QtCore.Signal()
    avatar_gallery_requested = QtCore.Signal()
    avatar_preset_requested = QtCore.Signal(str)
    tasks_requested = QtCore.Signal()
    pomodoro_requested = QtCore.Signal()
    snip_requested = QtCore.Signal()
    clear_chat_requested = QtCore.Signal()
    provider_change_requested = QtCore.Signal(str)
    system_tools_toggled = QtCore.Signal(bool)
    all_drives_toggled = QtCore.Signal(bool)
    voice_toggled = QtCore.Signal(bool)
    cricket_ticker_toggled = QtCore.Signal(bool)
    reset_pos_requested = QtCore.Signal()
    hide_requested = QtCore.Signal()
    quit_requested = QtCore.Signal()

    def __init__(self, config: CharacterConfig):
        super().__init__(
            None,
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
            | QtCore.Qt.WindowType.Tool,
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

        self._config = config
        self._state = "idle"  # idle | hover | thinking | talking | happy
        self._phase = 0.0
        self._blinking = False
        self._next_blink_ticks = 90
        self._happy_ticks = 0
        self._action_ticks = 0
        self._look_x = 0.0
        self._look_y = 0.0
        self._drag_origin: Optional[QtCore.QPoint] = None
        self._press_global: Optional[QtCore.QPoint] = None
        self._dragging = False

        self._pixmap: Optional[QtGui.QPixmap] = None
        self._movie: Optional[QtGui.QMovie] = None
        self._speech_text: str = ""
        self._speech_ticks = 0

        self._particles: List[Dict[str, float]] = [
            {
                "x": random.uniform(0.15, 0.85),
                "y": random.uniform(0.15, 0.90),
                "speed": random.uniform(0.006, 0.016),
                "size": random.uniform(2.0, 4.2),
                "phase_offset": random.uniform(0.0, 6.28),
            }
            for _ in range(6)
        ]

        self._anim_timer = QtCore.QTimer(self)
        self._anim_timer.timeout.connect(self._on_tick)
        self._anim_timer.start(33)

        self.apply_config(config)

    def apply_config(self, config: CharacterConfig) -> None:
        self._config = config
        size = max(40, min(260, int(config.character_size)))
        margin = 16
        self.setFixedSize(size + margin, size + margin + 18)
        self.setWindowOpacity(max(0.4, min(1.0, float(config.opacity))))
        self.setToolTip(
            f"{config.character_name} — Click to chat, drag to move, scroll wheel to resize, right-click for menu"
        )
        self._load_sprite(config.sprite_path)
        self.update()

    def _load_sprite(self, path_str: str) -> None:
        if self._movie is not None:
            self._movie.stop()
            self._movie.deleteLater()
            self._movie = None
        self._pixmap = None

        if not path_str:
            return
        p = Path(path_str)
        if not p.is_file():
            return

        reader = QtGui.QImageReader(str(p))
        if reader.supportsAnimation() and (reader.imageCount() > 1 or p.suffix.lower() == ".gif"):
            movie = QtGui.QMovie(str(p))
            if movie.isValid():
                movie.frameChanged.connect(lambda _: self.update())
                movie.start()
                self._movie = movie
                return

        pm = QtGui.QPixmap(str(p))
        if not pm.isNull():
            self._pixmap = pm

    def set_state(self, state: str) -> None:
        self._state = state
        self._action_ticks = 0
        if state == "happy":
            self._happy_ticks = 32
        self.update()

    def perform_action(self, action: str, duration_ms: int = 0) -> None:
        """Trigger a character-specific movement/emote (dance, play, think, sleep, sit, jump, idle)."""
        clean = (action or "idle").strip().lower()
        if clean == "think":
            clean = "thinking"
        default_durations = {
            "jump": 1400,
            "dance": 8500,
            "play": 8500,
            "thinking": 5000,
            "happy": 1200,
        }
        dur = duration_ms if duration_ms > 0 else default_durations.get(clean, 0)
        self._state = clean
        self._happy_ticks = 0
        self._action_ticks = max(1, dur // 33) if dur > 0 else 0
        labels = {
            "dance": "💃 Dancing!",
            "play": "🎮 Let's play!",
            "thinking": "🤔 Thinking...",
            "sleep": "😴 Zzz...",
            "sit": "🪑 Taking a seat.",
            "jump": "🦘 Boing!",
        }
        if clean in labels:
            self.show_speech_bubble(labels[clean], duration_ms=2200)
        self.update()

    def show_speech_bubble(self, text: str, duration_ms: int = 4500) -> None:
        cleaned = " ".join((text or "").split())
        if len(cleaned) > 95:
            cleaned = cleaned[:90] + "... [Click to read full]"
        self._speech_text = cleaned
        self._speech_ticks = max(1, duration_ms // 33)
        self.update()

    def _on_tick(self) -> None:
        self._phase += 0.08
        if self._happy_ticks > 0:
            self._happy_ticks -= 1
            if self._happy_ticks == 0 and self._state == "happy":
                self._state = "idle"
        if self._action_ticks > 0:
            self._action_ticks -= 1
            if self._action_ticks == 0 and self._state not in ("talking", "idle"):
                self._state = "idle"
        if self._speech_ticks > 0:
            self._speech_ticks -= 1
            if self._speech_ticks == 0:
                self._speech_text = ""

        self._next_blink_ticks -= 1
        if self._next_blink_ticks <= 0:
            if self._blinking:
                self._blinking = False
                self._next_blink_ticks = random.randint(70, 160)
            else:
                self._blinking = True
                self._next_blink_ticks = 4

        for pt in self._particles:
            pt["y"] -= pt["speed"]
            if pt["y"] < 0.05:
                pt["y"] = 0.95
                pt["x"] = random.uniform(0.15, 0.85)

        # Smooth global desktop cursor tracking for 2.5D perspective & gaze
        if not getattr(self, "_dragging", False):
            try:
                c_pos = QtGui.QCursor.pos()
                center_global = self.mapToGlobal(self.rect().center())
                dx = float(c_pos.x() - center_global.x())
                dy = float(c_pos.y() - center_global.y())
                # Smoothly track cursor across desktop (450px radius reaches full screen)
                target_lx = max(-1.0, min(1.0, dx / 450.0))
                target_ly = max(-1.0, min(1.0, dy / 450.0))
                self._look_x += (target_lx - self._look_x) * 0.20
                self._look_y += (target_ly - self._look_y) * 0.20
            except Exception:
                pass

        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)

        w, h = self.width(), self.height()
        size = max(40, min(260, int(self._config.character_size)))
        amp = max(1.5, size * 0.025)
        bob = math.sin(self._phase * (2.6 if self._state in ("talking", "happy") else 1.1)) * (
            amp * 1.6 if self._state in ("talking", "happy") else amp
        )
        hop = -abs(math.sin(self._phase * 4.5)) * max(4.0, size * 0.08) if self._state == "happy" else 0.0

        top_offset = 14.0 + bob + hop
        char_rect = QtCore.QRectF((w - size) / 2.0, top_offset, size, size)

        # Ambient Neon Halo & Particles
        preset = get_character_preset(self._config.character_id)
        accent_color = QtGui.QColor(preset.accent_color)

        glow_rad = size * 0.52
        center_pt = char_rect.center()
        pulse = 0.5 + 0.5 * math.sin(self._phase * 1.6)
        glow_alpha = int(28 + 22 * pulse)
        if self._state in ("talking", "happy"):
            glow_alpha = int(glow_alpha * 1.5)

        halo_grad = QtGui.QRadialGradient(center_pt, glow_rad)
        c0 = QtGui.QColor(accent_color)
        c0.setAlpha(glow_alpha)
        c1 = QtGui.QColor(accent_color)
        c1.setAlpha(glow_alpha // 2)
        c2 = QtGui.QColor(accent_color)
        c2.setAlpha(0)
        halo_grad.setColorAt(0.0, c0)
        halo_grad.setColorAt(0.65, c1)
        halo_grad.setColorAt(1.0, c2)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(halo_grad)
        p.drawEllipse(center_pt, glow_rad, glow_rad)

        for part in self._particles:
            part_x = char_rect.left() + part["x"] * size + math.sin(self._phase * 2.0 + part["phase_offset"]) * 6.0
            part_y = char_rect.top() + part["y"] * size
            part_sz = part["size"] * (0.8 + 0.4 * math.sin(self._phase * 3.0 + part["phase_offset"]))
            part_alpha = int(120 + 90 * math.sin(self._phase * 2.5 + part["phase_offset"]))
            c_part = QtGui.QColor(accent_color)
            c_part.setAlpha(max(20, min(240, part_alpha)))
            p.setBrush(c_part)
            p.drawEllipse(QtCore.QPointF(part_x, part_y), part_sz, part_sz)

        if self._movie is not None:
            frame = self._movie.currentPixmap()
            if not frame.isNull():
                scaled = frame.scaled(
                    size,
                    size,
                    QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                    QtCore.Qt.TransformationMode.SmoothTransformation,
                )
                x = char_rect.x() + (size - scaled.width()) / 2.0
                y = char_rect.y() + (size - scaled.height()) / 2.0
                p.drawPixmap(QtCore.QPointF(x, y), scaled)
        elif self._pixmap is not None:
            scaled = self._pixmap.scaled(
                size,
                size,
                QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                QtCore.Qt.TransformationMode.SmoothTransformation,
            )
            x = char_rect.x() + (size - scaled.width()) / 2.0
            y = char_rect.y() + (size - scaled.height()) / 2.0
            p.drawPixmap(QtCore.QPointF(x, y), scaled)
        else:
            paint_animated_character(
                self._config.character_id,
                p,
                char_rect,
                phase=self._phase,
                state=self._state,
                blinking=self._blinking,
                look_x=self._look_x,
                look_y=self._look_y,
            )

        # Comic speech bubble overlay with pointer tail
        if self._speech_text and w >= 100:
            font = QtGui.QFont("Segoe UI", 8, QtGui.QFont.Weight.DemiBold)
            p.setFont(font)
            fm = QtGui.QFontMetrics(font)
            text_rect = fm.boundingRect(
                QtCore.QRect(0, 0, w - 18, 54),
                QtCore.Qt.TextFlag.TextWordWrap,
                self._speech_text,
            )
            bw = min(w - 8, max(64.0, float(text_rect.width() + 18)))
            bh = float(text_rect.height() + 12)
            bx = (w - bw) / 2.0
            by = 2.0

            tail_w = 8.0
            tail_h = 5.0
            tail_cx = w / 2.0

            bubble_path = QtGui.QPainterPath()
            bubble_path.addRoundedRect(QtCore.QRectF(bx, by, bw, bh), 9.0, 9.0)

            tail_path = QtGui.QPainterPath()
            tail_path.moveTo(tail_cx - tail_w / 2.0, by + bh - 0.5)
            tail_path.lineTo(tail_cx, by + bh + tail_h)
            tail_path.lineTo(tail_cx + tail_w / 2.0, by + bh - 0.5)
            tail_path.closeSubpath()

            unified_path = bubble_path.united(tail_path)

            # Drop shadow
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(QtGui.QColor(0, 0, 0, 70))
            p.drawPath(unified_path.translated(0, 2.0))

            # Bubble background & accent colored border
            p.setPen(QtGui.QPen(accent_color, 1.5))
            p.setBrush(QtGui.QColor(15, 23, 42, 245))
            p.drawPath(unified_path)

            # Text inside
            p.setPen(QtGui.QColor("#f8fafc"))
            p.drawText(
                QtCore.QRectF(bx + 6, by + 4, bw - 12, bh - 8),
                QtCore.Qt.AlignmentFlag.AlignCenter | QtCore.Qt.TextFlag.TextWordWrap,
                self._speech_text,
            )
        p.end()

    def enterEvent(self, event: QtGui.QEnterEvent) -> None:  # noqa: N802
        if self._state == "idle":
            self._state = "hover"
        super().enterEvent(event)

    def leaveEvent(self, event: QtCore.QEvent) -> None:  # noqa: N802
        if self._state == "hover":
            self._state = "idle"
        # Let global desktop tracking smoothly guide gaze without jarring snap
        super().leaveEvent(event)

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            gpos = event.globalPosition().toPoint()
            self._press_global = gpos
            self._drag_origin = gpos - self.frameGeometry().topLeft()
            self._dragging = False
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        center = self.rect().center()
        pos = event.position()
        self._look_x = max(-1.0, min(1.0, (pos.x() - center.x()) / max(1.0, self.width() / 2)))
        self._look_y = max(-1.0, min(1.0, (pos.y() - center.y()) / max(1.0, self.height() / 2)))

        if self._drag_origin is not None and (event.buttons() & QtCore.Qt.MouseButton.LeftButton):
            gpos = event.globalPosition().toPoint()
            if self._press_global is not None and (gpos - self._press_global).manhattanLength() > 6:
                self._dragging = True
            if self._dragging:
                target = gpos - self._drag_origin
                self.move(target)
                self.moved.emit(target.x(), target.y())
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            was_dragging = self._dragging
            self._drag_origin = None
            self._press_global = None
            self._dragging = False
            if not was_dragging:
                self.set_state("happy")
                self.clicked.emit()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def wheelEvent(self, event: QtGui.QWheelEvent) -> None:  # noqa: N802
        dy = event.angleDelta().y()
        if dy != 0:
            step = 8 if dy > 0 else -8
            current = max(40, min(260, int(self._config.character_size)))
            new_size = max(40, min(260, current + step))
            if new_size != current:
                self.size_change_requested.emit(new_size)
            event.accept()
            return
        super().wheelEvent(event)

    def contextMenuEvent(self, event: QtGui.QContextMenuEvent) -> None:  # noqa: N802
        menu = QtWidgets.QMenu(self)
        menu.setStyleSheet(
            "QMenu{background:#111827;color:#e5e7eb;border:1px solid #334155;padding:4px;}"
            "QMenu::item{padding:6px 14px;border-radius:4px;}"
            "QMenu::item:selected{background:#2563eb;}"
        )
        act_chat = menu.addAction(f"Chat with {self._config.character_name}")
        actions_menu = menu.addMenu("🎭 Actions & Emotes")
        for act_id, act_label in [
            ("dance", "💃 Dance"),
            ("play", "🎮 Play"),
            ("thinking", "🤔 Think"),
            ("sit", "🪑 Sit"),
            ("sleep", "😴 Sleep"),
            ("jump", "🦘 Jump"),
            ("idle", "✨ Idle / Wake Up"),
        ]:
            ea = actions_menu.addAction(act_label)
            ea.setCheckable(True)
            ea.setChecked(self._state == act_id)
            ea.triggered.connect(lambda _=False, a=act_id: self.perform_action(a))
        act_snip = menu.addAction("📸 Snip Screen & Ask AI (Ctrl+Shift+S)")
        act_pomodoro = menu.addAction("🍅 Pomodoro Focus Timer...")
        act_greet = menu.addAction("Greet Me / Daily Topics")
        act_tasks = menu.addAction("📋 Tasks & Reminders...")
        act_customize = menu.addAction("Customize Character & Persona...")
        act_gallery = menu.addAction("Choose Character Avatar (Gallery)...")

        avatar_menu = menu.addMenu("Switch Character Avatar")
        for pid, preset in CHARACTER_PRESETS.items():
            pa = avatar_menu.addAction(f"{preset.name} ({preset.category})")
            pa.setCheckable(True)
            pa.setChecked(self._config.character_id == pid and not self._config.sprite_path)
            pa.triggered.connect(lambda _=False, p_id=pid: self.avatar_preset_requested.emit(p_id))

        act_sprite = menu.addAction("Choose Sprite Image / GIF...")

        size_menu = menu.addMenu("Character Size")
        for preset_sz, label in [
            (48, "Tiny (48 px)"),
            (72, "Small (72 px)"),
            (104, "Medium (104 px)"),
            (140, "Large (140 px)"),
            (180, "Extra Large (180 px)"),
        ]:
            sa = size_menu.addAction(label)
            sa.setCheckable(True)
            sa.setChecked(abs(int(self._config.character_size) - preset_sz) <= 6)
            sa.triggered.connect(lambda _=False, s=preset_sz: self.size_change_requested.emit(s))

        act_clear_chat = menu.addAction("Clear Conversation")
        act_sys_tools = menu.addAction("PC & File Control Tools")
        act_sys_tools.setCheckable(True)
        act_sys_tools.setChecked(self._config.enable_system_tools)
        act_all_drives = menu.addAction("Control All Drives (Full PC)")
        act_all_drives.setCheckable(True)
        act_all_drives.setChecked(self._config.allow_all_user_folders)
        act_voice = menu.addAction("🔊 Neural Voice Output (Edge-TTS)")
        act_voice.setCheckable(True)
        act_voice.setChecked(bool(getattr(self._config, "tts_enabled", True)))
        act_ticker = menu.addAction("🏏 Live Cricket Ticker Pill")
        act_ticker.setCheckable(True)
        act_ticker.setChecked(bool(getattr(self._config, "cricket_ticker_enabled", True)))
        menu.addSeparator()

        prov_menu = menu.addMenu("Switch Provider")
        for pid, spec in chatbot.PROVIDER_SPECS.items():
            a = prov_menu.addAction(spec["label"])
            a.setCheckable(True)
            a.setChecked(self._config.provider == pid)
            a.triggered.connect(lambda _=False, p=pid: self.provider_change_requested.emit(p))

        act_reset = menu.addAction("Reset Position")
        act_hide = menu.addAction("Hide to Tray")
        menu.addSeparator()
        act_quit = menu.addAction("Quit")

        chosen = menu.exec(event.globalPos())
        if chosen == act_chat:
            self.clicked.emit()
        elif chosen == act_snip:
            self.snip_requested.emit()
        elif chosen == act_pomodoro:
            self.pomodoro_requested.emit()
        elif chosen == act_greet:
            self.greet_requested.emit()
        elif chosen == act_tasks:
            self.tasks_requested.emit()
        elif chosen == act_customize:
            self.open_settings_requested.emit()
        elif chosen == act_gallery:
            self.avatar_gallery_requested.emit()
        elif chosen == act_sprite:
            self._browse_sprite()
        elif chosen == act_clear_chat:
            self.clear_chat_requested.emit()
        elif chosen == act_sys_tools:
            self.system_tools_toggled.emit(act_sys_tools.isChecked())
        elif chosen == act_all_drives:
            self.all_drives_toggled.emit(act_all_drives.isChecked())
        elif chosen == act_voice:
            self.voice_toggled.emit(act_voice.isChecked())
        elif chosen == act_ticker:
            self.cricket_ticker_toggled.emit(act_ticker.isChecked())
        elif chosen == act_reset:
            self.reset_pos_requested.emit()
        elif chosen == act_hide:
            self.hide_requested.emit()
        elif chosen == act_quit:
            self.quit_requested.emit()

    def _browse_sprite(self) -> None:
        file_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Choose Character Image or GIF",
            "",
            "Images (*.png *.gif *.webp *.jpg *.jpeg *.bmp)",
        )
        if file_path:
            self.sprite_dropped.emit(file_path)

    def dragEnterEvent(self, event: QtGui.QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() in IMAGE_EXTENSIONS:
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event: QtGui.QDropEvent) -> None:  # noqa: N802
        for url in event.mimeData().urls():
            if url.isLocalFile():
                local = url.toLocalFile()
                if Path(local).suffix.lower() in IMAGE_EXTENSIONS:
                    self.sprite_dropped.emit(local)
                    event.acceptProposedAction()
                    return
        event.ignore()


# ============================================================
# FLOW LAYOUT & FLOATING WAKE-UP GREETING BUBBLE
# ============================================================

class FlowLayout(QtWidgets.QLayout):
    """Wrapping horizontal layout so topic pills never overflow narrow drawers."""

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None, margin: int = 0, h_spacing: int = 6, v_spacing: int = 5):
        super().__init__(parent)
        self._items: List[QtWidgets.QLayoutItem] = []
        self._h_space = h_spacing
        self._v_space = v_spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def __del__(self) -> None:
        while self._items:
            self.takeAt(0)

    def addItem(self, item: QtWidgets.QLayoutItem) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> Optional[QtWidgets.QLayoutItem]:  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> Optional[QtWidgets.QLayoutItem]:  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> QtCore.Qt.Orientation:  # noqa: N802
        return QtCore.Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._do_layout(QtCore.QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QtCore.QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QtCore.QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QtCore.QSize:  # noqa: N802
        size = QtCore.QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QtCore.QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def clear_widgets(self) -> None:
        while self._items:
            item = self.takeAt(0)
            if item is not None:
                w = item.widget()
                if w is not None:
                    w.setParent(None)
                    w.deleteLater()

    def _do_layout(self, rect: QtCore.QRect, test_only: bool) -> int:
        m = self.contentsMargins()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = eff.x()
        y = eff.y()
        line_h = 0
        for item in self._items:
            w = item.widget()
            if w is not None and w.isHidden():
                continue
            hint = item.sizeHint()
            next_x = x + hint.width() + self._h_space
            if line_h > 0 and next_x - self._h_space > eff.right():
                x = eff.x()
                y += line_h + self._v_space
                next_x = x + hint.width() + self._h_space
                line_h = 0
            if not test_only:
                item.setGeometry(QtCore.QRect(QtCore.QPoint(x, y), hint))
            x = next_x
            line_h = max(line_h, hint.height())
        return (y + line_h - rect.y()) + m.bottom()


class WakeupBubbleWidget(QtWidgets.QWidget):
    """Frameless floating wake-up bubble visible even when the pet sprite is small (< 115px)."""

    chat_requested = QtCore.Signal()
    dismissed = QtCore.Signal()

    def __init__(self, character_name: str = "Lumi"):
        super().__init__(
            None,
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
            | QtCore.Qt.WindowType.Tool,
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self._card = QtWidgets.QFrame()
        self._card.setObjectName("wakeupBubbleCard")
        self._card.setStyleSheet(
            """
            #wakeupBubbleCard {
                background: #0f172a;
                border: 1.5px solid #38bdf8;
                border-radius: 12px;
            }
            QLabel { color: #e2e8f0; background: transparent; border: none; }
            QPushButton#bubbleCloseBtn {
                background: #1e293b;
                color: #94a3b8;
                border: 1px solid #334155;
                border-radius: 9px;
                font-size: 11px;
                font-weight: 700;
                padding: 0px;
            }
            QPushButton#bubbleCloseBtn:hover { background: #334155; color: #f8fafc; }
            """
        )
        self._card.setMaximumWidth(270)
        outer.addWidget(self._card)

        col = QtWidgets.QVBoxLayout(self._card)
        col.setContentsMargins(10, 8, 10, 8)
        col.setSpacing(4)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(6)
        self._title_lbl = QtWidgets.QLabel(f"{character_name or 'Lumi'} · Ready")
        self._title_lbl.setStyleSheet("color:#38bdf8;font-size:11px;font-weight:700;")
        close_btn = QtWidgets.QPushButton("×")
        close_btn.setObjectName("bubbleCloseBtn")
        close_btn.setFixedSize(18, 18)
        close_btn.setCursor(QtCore.Qt.CursorShape.ArrowCursor)
        close_btn.clicked.connect(self.dismiss_bubble)
        top.addWidget(self._title_lbl, 1)
        top.addWidget(close_btn)
        col.addLayout(top)

        self._msg_lbl = QtWidgets.QLabel("")
        self._msg_lbl.setWordWrap(True)
        self._msg_lbl.setMaximumWidth(246)
        self._msg_lbl.setStyleSheet("color:#f8fafc;font-size:12px;line-height:1.35;")
        col.addWidget(self._msg_lbl)

        self._hint_lbl = QtWidgets.QLabel("Click to open chat & daily topics")
        self._hint_lbl.setStyleSheet("color:#93c5fd;font-size:10px;")
        col.addWidget(self._hint_lbl)

        self._hide_timer = QtCore.QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.dismiss_bubble)

    def set_character_name(self, name: str) -> None:
        self._title_lbl.setText(f"{(name or 'Lumi').strip() or 'Lumi'} · Ready")

    def show_for_character(self, char_geo: QtCore.QRect, text: str, duration_ms: int = 12000) -> None:
        self._msg_lbl.setText((text or "").strip())
        self.adjustSize()
        self.reposition_near(char_geo)
        self.show()
        self.raise_()
        self._hide_timer.start(max(1500, int(duration_ms)))

    def reposition_near(self, char_geo: QtCore.QRect) -> None:
        screen = QtGui.QGuiApplication.screenAt(char_geo.center()) or QtGui.QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else QtCore.QRect(0, 0, 1280, 720)
        bw, bh = max(self.width(), self.sizeHint().width()), max(self.height(), self.sizeHint().height())
        if char_geo.center().x() > avail.center().x():
            bx = char_geo.left() - bw - 8
        else:
            bx = char_geo.right() + 8
        bx = max(avail.left() + 8, min(avail.right() - bw - 8, bx))
        by = max(avail.top() + 8, min(avail.bottom() - bh - 8, char_geo.center().y() - bh // 2))
        self.move(bx, by)

    def dismiss_bubble(self) -> None:
        self._hide_timer.stop()
        self.hide()
        self.dismissed.emit()

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._hide_timer.stop()
            self.hide()
            self.chat_requested.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class CricketTickerWidget(QtWidgets.QWidget):
    """Compact docked floating pill showing real-time live cricket scores beside the companion.
    Supports cycling through active matches (‹ / ›) and picking specific matches from a dropdown menu.
    """

    score_clicked = QtCore.Signal(str, str)  # (match_id, title)
    refresh_requested = QtCore.Signal()
    dismissed = QtCore.Signal()
    match_selected = QtCore.Signal(str, str)  # (match_id, title)
    view_all_requested = QtCore.Signal()

    def __init__(self, character_name: str = "Lumi", theme: Optional[UITheme] = None):
        super().__init__(
            None,
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
            | QtCore.Qt.WindowType.Tool,
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

        self._match_id = ""
        self._title = "Live Cricket"
        self._accent = theme.accent_color if theme else "#38bdf8"
        self._available_matches: List[Dict[str, Any]] = []
        self._current_index: int = 0

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self._card = QtWidgets.QFrame()
        self._card.setObjectName("cricketTickerCard")
        self._card.setFixedWidth(295)
        outer.addWidget(self._card)

        col = QtWidgets.QVBoxLayout(self._card)
        col.setContentsMargins(10, 7, 10, 8)
        col.setSpacing(3)

        # Header: Live badge, Title, Match Selector, Prev, Index, Next, Refresh, Close
        top = QtWidgets.QHBoxLayout()
        top.setSpacing(4)

        self._live_badge = QtWidgets.QLabel("● LIVE")
        self._live_badge.setStyleSheet(
            "background:#ef4444;color:#ffffff;border-radius:4px;padding:1px 5px;font-weight:800;font-size:9px;"
        )
        top.addWidget(self._live_badge)

        self._title_lbl = QtWidgets.QLabel("🏏 Cricket Live")
        self._title_lbl.setStyleSheet("font-size:11.5px;font-weight:700;color:#f8fafc;")
        top.addWidget(self._title_lbl, 1)

        # Match dropdown selector button
        self._menu_btn = QtWidgets.QPushButton("▾")
        self._menu_btn.setFixedSize(16, 16)
        self._menu_btn.setToolTip("Select active cricket match...")
        self._menu_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._menu_btn.clicked.connect(self._show_match_picker_menu)
        top.addWidget(self._menu_btn)

        # Prev match button
        self._prev_btn = QtWidgets.QPushButton("‹")
        self._prev_btn.setFixedSize(15, 16)
        self._prev_btn.setToolTip("Previous active match")
        self._prev_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._prev_btn.clicked.connect(self._select_previous_match)
        top.addWidget(self._prev_btn)

        # Match index counter (e.g. 1/3)
        self._idx_lbl = QtWidgets.QLabel("")
        self._idx_lbl.setStyleSheet("font-size:9px;font-weight:700;color:#94a3b8;")
        top.addWidget(self._idx_lbl)

        # Next match button
        self._next_btn = QtWidgets.QPushButton("›")
        self._next_btn.setFixedSize(15, 16)
        self._next_btn.setToolTip("Next active match")
        self._next_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._next_btn.clicked.connect(self._select_next_match)
        top.addWidget(self._next_btn)

        # Refresh button
        self._refresh_btn = QtWidgets.QPushButton("🔄")
        self._refresh_btn.setFixedSize(16, 16)
        self._refresh_btn.setToolTip("Refresh Live Score")
        self._refresh_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._refresh_btn.clicked.connect(self.refresh_requested.emit)
        top.addWidget(self._refresh_btn)

        # Close button
        self._close_btn = QtWidgets.QPushButton("×")
        self._close_btn.setFixedSize(16, 16)
        self._close_btn.setToolTip("Dismiss Ticker")
        self._close_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._close_btn.clicked.connect(self.dismiss_ticker)
        top.addWidget(self._close_btn)
        col.addLayout(top)

        # Score line
        self._score_lbl = QtWidgets.QLabel("Loading score...")
        self._score_lbl.setStyleSheet(f"font-size:13px;font-weight:700;color:{self._accent};")
        col.addWidget(self._score_lbl)

        # Status / Subtitle line
        self._status_lbl = QtWidgets.QLabel("Checking Cricbuzz...")
        self._status_lbl.setStyleSheet("font-size:10px;color:#94a3b8;")
        self._status_lbl.setWordWrap(True)
        col.addWidget(self._status_lbl)

        self._apply_style()

    def _apply_style(self) -> None:
        self._card.setStyleSheet(
            f"""
            #cricketTickerCard {{
                background: rgba(15, 23, 42, 0.94);
                border: 1.5px solid {self._accent};
                border-radius: 12px;
            }}
            QLabel {{ background: transparent; border: none; }}
            QPushButton {{
                background: transparent;
                color: #94a3b8;
                border: none;
                font-weight: 700;
                padding: 0;
            }}
            QPushButton:hover {{
                color: #ffffff;
                background: rgba(255, 255, 255, 0.12);
                border-radius: 3px;
            }}
            """
        )
        self._score_lbl.setStyleSheet(f"font-size:13px;font-weight:700;color:{self._accent};")

    def apply_theme(self, theme: UITheme) -> None:
        if theme:
            self._accent = theme.accent_color
            self._apply_style()

    def _render_current_match(self) -> None:
        if not self._available_matches:
            self._idx_lbl.setText("")
            self._prev_btn.hide()
            self._next_btn.hide()
            return

        total = len(self._available_matches)
        if self._current_index < 0 or self._current_index >= total:
            self._current_index = 0

        cur = self._available_matches[self._current_index]
        self._match_id = str(cur.get("match_id") or "")
        title = cur.get("title") or "Cricket Match"
        self._title = title
        self._title_lbl.setText(f"🏏 {title[:18]}")

        is_live = bool(cur.get("is_live", False))
        if is_live:
            self._live_badge.setText("● LIVE")
            self._live_badge.setStyleSheet(
                "background:#ef4444;color:#ffffff;border-radius:4px;padding:1px 5px;font-weight:800;font-size:9px;"
            )
            self._live_badge.show()
        else:
            state = cur.get("state") or "Result"
            self._live_badge.setText(state.upper()[:7])
            self._live_badge.setStyleSheet(
                "background:#334155;color:#94a3b8;border-radius:4px;padding:1px 5px;font-weight:700;font-size:9px;"
            )
            self._live_badge.show()

        score = cur.get("score") or "Score unavailable"
        self._score_lbl.setText(score)

        status = cur.get("status") or ""
        self._status_lbl.setText(status)

        if total > 1:
            self._idx_lbl.setText(f"{self._current_index + 1}/{total}")
            self._idx_lbl.show()
            self._prev_btn.show()
            self._next_btn.show()
        else:
            self._idx_lbl.hide()
            self._prev_btn.hide()
            self._next_btn.hide()

        self.adjustSize()

    def _select_previous_match(self) -> None:
        if self._available_matches:
            self._current_index = (self._current_index - 1) % len(self._available_matches)
            self._render_current_match()
            self.match_selected.emit(self._match_id, self._title)

    def _select_next_match(self) -> None:
        if self._available_matches:
            self._current_index = (self._current_index + 1) % len(self._available_matches)
            self._render_current_match()
            self.match_selected.emit(self._match_id, self._title)

    def switch_to_match_id(self, match_id: str) -> None:
        if not match_id:
            self._match_id = ""
            self.match_selected.emit("", "")
            return

        for idx, m in enumerate(self._available_matches):
            if m.get("match_id") == match_id:
                self._current_index = idx
                self._render_current_match()
                self.match_selected.emit(self._match_id, self._title)
                return

        self._match_id = match_id
        self.match_selected.emit(self._match_id, self._title)

    def _show_match_picker_menu(self) -> None:
        menu = QtWidgets.QMenu(self)
        menu.setStyleSheet(
            f"""
            QMenu {{
                background-color: #0f172a;
                color: #f8fafc;
                border: 1px solid {self._accent};
                border-radius: 8px;
                padding: 4px;
                font-size: 11px;
            }}
            QMenu::item {{
                padding: 5px 12px;
                border-radius: 4px;
            }}
            QMenu::item:selected {{
                background-color: {self._accent}33;
                color: #ffffff;
            }}
            QMenu::separator {{
                height: 1px;
                background: #334155;
                margin: 4px 6px;
            }}
            """
        )

        if self._available_matches:
            for idx, m in enumerate(self._available_matches):
                dot = "● " if m.get("is_live") else "○ "
                sc = f" ({m.get('score', '')[:16]})" if m.get("score") and m.get("score") != "Yet to bat" else ""
                act = menu.addAction(f"{dot}{m.get('title')}{sc}")
                act.setCheckable(True)
                act.setChecked(m.get("match_id") == self._match_id)
                act.triggered.connect(lambda _=False, mid=m.get("match_id"): self.switch_to_match_id(mid))
            menu.addSeparator()

        act_auto = menu.addAction("🔄 Auto-track Top Live Match")
        act_auto.triggered.connect(lambda: self.switch_to_match_id(""))

        act_all = menu.addAction("🌐 View All Matches in Chat...")
        act_all.triggered.connect(self.view_all_requested.emit)

        menu.addSeparator()
        act_dismiss = menu.addAction("✕ Dismiss Ticker")
        act_dismiss.triggered.connect(self.dismiss_ticker)

        menu.exec(self._menu_btn.mapToGlobal(QtCore.QPoint(0, self._menu_btn.height() + 2)))

    def contextMenuEvent(self, event: QtGui.QContextMenuEvent) -> None:  # noqa: N802
        self._show_match_picker_menu()
        event.accept()

    @QtCore.Slot(object)
    def update_data(self, data: Dict[str, Any]) -> None:
        if not data:
            return

        matches = data.get("available_matches") or []
        if not matches and data.get("match_id"):
            matches = [data]
        self._available_matches = matches

        target_mid = self._match_id or data.get("match_id")
        found_idx = -1
        if target_mid and matches:
            for idx, m in enumerate(matches):
                if m.get("match_id") == target_mid:
                    found_idx = idx
                    break

        if found_idx >= 0:
            self._current_index = found_idx
        elif "current_index" in data and 0 <= data["current_index"] < len(matches):
            self._current_index = data["current_index"]
        else:
            self._current_index = 0

        self._render_current_match()

    def reposition_near(self, char_geo: QtCore.QRect, popup_geo: Optional[QtCore.QRect] = None) -> None:
        screen = QtGui.QGuiApplication.screenAt(char_geo.center()) or QtGui.QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else QtCore.QRect(0, 0, 1280, 720)
        tw = max(self.width(), self.sizeHint().width(), 265)
        th = max(self.height(), self.sizeHint().height(), 60)

        # Default: docked above the character
        by = char_geo.top() - th - 8
        bx = char_geo.center().x() - tw // 2

        # If chat popup is open on the left, shift ticker to align with character's left or right
        if popup_geo and popup_geo.isValid():
            ticker_test = QtCore.QRect(bx, by, tw, th)
            if ticker_test.intersects(popup_geo):
                cand_x = popup_geo.right() + 8
                if cand_x + tw <= avail.right() - 8:
                    bx = cand_x
                elif char_geo.left() - tw - 8 >= avail.left() + 8 and not popup_geo.intersects(QtCore.QRect(char_geo.left() - tw - 8, by, tw, th)):
                    bx = char_geo.left() - tw - 8

        # If ticker goes above screen top, place it beside character
        if by < avail.top() + 8:
            by = char_geo.top()
            if char_geo.center().x() > avail.center().x():
                bx = char_geo.left() - tw - 8
            else:
                bx = char_geo.right() + 8

        bx = max(avail.left() + 8, min(avail.right() - tw - 8, bx))
        by = max(avail.top() + 8, min(avail.bottom() - th - 8, by))
        self.move(bx, by)

    def dismiss_ticker(self) -> None:
        self.hide()
        self.dismissed.emit()

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._drag_start_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._dragged = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if (event.buttons() & QtCore.Qt.MouseButton.LeftButton) and hasattr(self, "_drag_start_pos"):
            delta = event.globalPosition().toPoint() - self._drag_start_pos - self.frameGeometry().topLeft()
            if delta.manhattanLength() > 3:
                self._dragged = True
                new_pos = event.globalPosition().toPoint() - self._drag_start_pos
                self.move(new_pos)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            if not getattr(self, "_dragged", False):
                self.score_clicked.emit(self._match_id, self._title)
            self._dragged = False
            event.accept()
            return
        super().mouseReleaseEvent(event)


# ============================================================
# CHAT POPUP DRAWER
# ============================================================

class PromptInputBox(QtWidgets.QPlainTextEdit):
    submit_requested = QtCore.Signal()

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:  # noqa: N802
        if event.key() in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter):
            if not (event.modifiers() & QtCore.Qt.KeyboardModifier.ShiftModifier):
                event.accept()
                self.submit_requested.emit()
                return
        super().keyPressEvent(event)


# ============================================================
# SCREEN SNIPPING OVERLAY
# ============================================================

class ScreenSnippingOverlay(QtWidgets.QDialog):
    """Fullscreen screen snipping overlay for interactive region capture."""
    snipped = QtCore.Signal(str)  # Emits base64-encoded PNG string of snipped region

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None):
        super().__init__(parent)
        self.setWindowFlags(
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
            | QtCore.Qt.WindowType.Tool
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setCursor(QtCore.Qt.CursorShape.CrossCursor)

        screen = QtGui.QGuiApplication.primaryScreen()
        if screen:
            self._full_pixmap = screen.grabWindow(0)
            self.setGeometry(screen.geometry())
        else:
            self._full_pixmap = QtGui.QPixmap()

        self._start_pos: Optional[QtCore.QPoint] = None
        self._current_pos: Optional[QtCore.QPoint] = None
        self._rubber_band = QtWidgets.QRubberBand(QtWidgets.QRubberBand.Shape.Rectangle, self)

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        painter = QtGui.QPainter(self)
        if not self._full_pixmap.isNull():
            painter.drawPixmap(0, 0, self._full_pixmap)
        # Dim veil
        painter.fillRect(self.rect(), QtGui.QColor(15, 23, 42, 130))

        # Instructions banner at top center
        banner_rect = QtCore.QRect((self.width() - 440) // 2, 28, 440, 36)
        painter.setBrush(QtGui.QColor(15, 23, 42, 230))
        painter.setPen(QtGui.QPen(QtGui.QColor("#38bdf8"), 1.5))
        painter.drawRoundedRect(banner_rect, 8, 8)
        painter.setPen(QtGui.QColor("#f8fafc"))
        painter.setFont(QtGui.QFont("Segoe UI", 11, QtGui.QFont.Weight.Bold))
        painter.drawText(
            banner_rect,
            QtCore.Qt.AlignmentFlag.AlignCenter,
            "📸 Click & Drag to snip region · Esc to cancel",
        )

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._start_pos = event.pos()
            self._current_pos = event.pos()
            self._rubber_band.setGeometry(QtCore.QRect(self._start_pos, QtCore.QSize()))
            self._rubber_band.show()

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if self._start_pos is not None:
            self._current_pos = event.pos()
            rect = QtCore.QRect(self._start_pos, self._current_pos).normalized()
            self._rubber_band.setGeometry(rect)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton and self._start_pos is not None:
            self._rubber_band.hide()
            rect = QtCore.QRect(self._start_pos, event.pos()).normalized()
            self.close()

            if rect.width() > 10 and rect.height() > 10 and not self._full_pixmap.isNull():
                cropped = self._full_pixmap.copy(rect)
                ba = QtCore.QByteArray()
                buf = QtCore.QBuffer(ba)
                buf.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
                cropped.save(buf, "PNG")
                b64 = base64.b64encode(ba.data()).decode("ascii")
                self.snipped.emit(b64)

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:  # noqa: N802
        if event.key() == QtCore.Qt.Key.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)


class MessageWheelFilter(QtCore.QObject):
    """Forward mouse wheel events from chat bubble viewports to the main message scroll area."""

    def __init__(self, target_scroll: Optional[QtWidgets.QScrollArea] = None, parent: Optional[QtCore.QObject] = None):
        super().__init__(parent)
        self._scroll = target_scroll

    def eventFilter(self, watched: QtCore.QObject, event: QtCore.QEvent) -> bool:
        if event.type() == QtCore.QEvent.Type.Wheel and self._scroll is not None:
            QtWidgets.QApplication.sendEvent(self._scroll.viewport(), event)
            return True
        return super().eventFilter(watched, event)


class ChatPopupWindow(QtWidgets.QWidget):
    send_message = QtCore.Signal(str)
    send_message_with_images = QtCore.Signal(str, list)
    stop_requested = QtCore.Signal()
    clear_requested = QtCore.Signal()
    settings_requested = QtCore.Signal()
    tasks_requested = QtCore.Signal()
    pomodoro_requested = QtCore.Signal()
    snip_requested = QtCore.Signal()
    mock_mode_requested = QtCore.Signal()
    provider_switch_requested = QtCore.Signal(str, str)
    enable_web_tools_requested = QtCore.Signal()
    briefing_requested = QtCore.Signal()
    voice_toggled = QtCore.Signal(bool)
    narrate_requested = QtCore.Signal(str, object)
    narrate_pause_toggled = QtCore.Signal()
    narrate_stop_requested = QtCore.Signal()
    narrate_speed_changed = QtCore.Signal(float)
    mic_toggled = QtCore.Signal()
    new_chat_requested = QtCore.Signal()
    session_selected = QtCore.Signal(str)
    session_renamed = QtCore.Signal(str, str)
    session_deleted = QtCore.Signal(str)
    session_search_changed = QtCore.Signal(str)
    alexa_mode_toggled = QtCore.Signal(bool)

    def __init__(self, config: CharacterConfig):
        super().__init__(
            None,
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
            | QtCore.Qt.WindowType.Tool,
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.resize(410, 580)
        self.setMinimumSize(380, 480)
        self.setMaximumSize(750, 950)

        self._config = config
        self._pinned = False
        self._drag_offset: Optional[QtCore.QPoint] = None
        self._streaming_bubble: Optional[QtWidgets.QTextBrowser] = None
        self._attached_images: List[str] = []
        self._streaming_text = ""
        self._wake_card: Optional[QtWidgets.QFrame] = None
        self._wake_briefing_browser: Optional[QtWidgets.QTextBrowser] = None
        self._wake_dismissed: bool = False
        self._files_chip: Optional[QtWidgets.QPushButton] = None
        self._user_scrolled_up = False
        self._bubble_wheel_filter = MessageWheelFilter(None, self)

        self._build_ui()
        self.apply_config(config)

    def _build_ui(self) -> None:
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        theme = get_ui_theme(getattr(self._config, "ui_theme", "auto"), character_id=getattr(self._config, "character_id", "lumi"))
        self._frame = QtWidgets.QFrame()
        self._frame.setObjectName("popupFrame")
        self._frame.setStyleSheet(get_chat_frame_qss(theme))
        outer.addWidget(self._frame)

        root = QtWidgets.QVBoxLayout(self._frame)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(8)

        # Header
        self._header = QtWidgets.QWidget()
        self._header.setCursor(QtCore.Qt.CursorShape.SizeAllCursor)
        hbox = QtWidgets.QHBoxLayout(self._header)
        hbox.setContentsMargins(0, 0, 0, 4)
        hbox.setSpacing(6)

        self._avatar_lbl = QtWidgets.QLabel()
        self._avatar_lbl.setFixedSize(36, 36)
        self._avatar_lbl.setStyleSheet("border-radius:18px;border:1.5px solid #38bdf8;padding:1px;background:#111827;")
        hbox.addWidget(self._avatar_lbl)

        title_col = QtWidgets.QVBoxLayout()
        title_col.setSpacing(1)
        self._name_lbl = QtWidgets.QLabel("Lumi")
        self._name_lbl.setStyleSheet("font-size: 14px; font-weight: 700; color: #f8fafc;")

        status_row = QtWidgets.QHBoxLayout()
        status_row.setSpacing(5)
        self._status_dot = QtWidgets.QLabel()
        self._status_dot.setFixedSize(8, 8)
        self._status_dot.setStyleSheet("border-radius:4px;background:#22c55e;")
        status_row.addWidget(self._status_dot)

        self._status_lbl = QtWidgets.QLabel("Ready")
        self._status_lbl.setStyleSheet("font-size: 11px; color: #94a3b8;")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        status_row.addWidget(self._status_lbl, 1)
        title_col.addWidget(self._name_lbl)
        title_col.addLayout(status_row)
        hbox.addLayout(title_col, 1)

        self._pin_btn = QtWidgets.QPushButton("Pin")
        self._pin_btn.setCheckable(True)
        self._pin_btn.setToolTip("Keep window open")
        self._pin_btn.toggled.connect(self._on_pin_toggled)
        hbox.addWidget(self._pin_btn)

        self._chats_btn = QtWidgets.QPushButton("💬")
        self._chats_btn.setCheckable(True)
        self._chats_btn.setFixedWidth(28)
        self._chats_btn.setToolTip("Saved Chats & History")
        self._chats_btn.toggled.connect(self._on_chats_drawer_toggled)
        hbox.addWidget(self._chats_btn)

        new_chat_btn = QtWidgets.QPushButton("＋")
        new_chat_btn.setFixedWidth(26)
        new_chat_btn.setToolTip("Start a New Chat")
        new_chat_btn.clicked.connect(self.new_chat_requested.emit)
        hbox.addWidget(new_chat_btn)

        self._voice_btn = QtWidgets.QPushButton("🔊")
        self._voice_btn.setToolTip("Toggle Neural Voice Output (Edge-TTS)")
        self._voice_btn.setCheckable(True)
        self._voice_btn.setFixedWidth(28)
        is_voice_on = bool(getattr(self._config, "tts_enabled", True))
        self._voice_btn.setChecked(is_voice_on)
        self._voice_btn.setText("🔊" if is_voice_on else "🔇")
        self._voice_btn.toggled.connect(self._on_voice_toggled)
        hbox.addWidget(self._voice_btn)

        self._alexa_btn = QtWidgets.QPushButton("🎧")
        self._alexa_btn.setCheckable(True)
        self._alexa_btn.setFixedWidth(28)
        is_alexa_on = bool(getattr(self._config, "alexa_mode_enabled", False))
        self._alexa_btn.setChecked(is_alexa_on)
        self._update_alexa_btn_style(is_alexa_on)
        self._alexa_btn.toggled.connect(self._on_alexa_btn_toggled)
        hbox.addWidget(self._alexa_btn)

        settings_btn = QtWidgets.QPushButton("Edit")
        settings_btn.setToolTip("Customize character name, size & persona")
        settings_btn.clicked.connect(self.settings_requested.emit)
        hbox.addWidget(settings_btn)

        clear_btn = QtWidgets.QPushButton("Clear")
        clear_btn.clicked.connect(self.clear_requested.emit)
        hbox.addWidget(clear_btn)

        close_btn = QtWidgets.QPushButton("×")
        close_btn.setFixedWidth(24)
        close_btn.clicked.connect(self.hide_animated)
        hbox.addWidget(close_btn)
        root.addWidget(self._header)

        # Collapsible Saved Chats Drawer
        self._sessions_drawer = QtWidgets.QFrame()
        self._sessions_drawer.setVisible(False)
        self._sessions_drawer.setStyleSheet(
            "QFrame { background: rgba(15, 23, 42, 0.96); border: 1px solid #334155; border-radius: 10px; }"
        )
        sd_layout = QtWidgets.QVBoxLayout(self._sessions_drawer)
        sd_layout.setContentsMargins(8, 8, 8, 8)
        sd_layout.setSpacing(6)

        sd_top = QtWidgets.QHBoxLayout()
        sd_top.setSpacing(6)
        self._session_search_edit = QtWidgets.QLineEdit()
        self._session_search_edit.setPlaceholderText("Search saved chats...")
        self._session_search_edit.setStyleSheet(
            "QLineEdit { background: #1e293b; color: #f8fafc; border: 1px solid #475569; border-radius: 6px; padding: 4px 8px; font-size: 11px; }"
        )
        self._session_search_edit.textChanged.connect(self.session_search_changed.emit)
        sd_top.addWidget(self._session_search_edit, 1)

        sd_new_btn = QtWidgets.QPushButton("+ New")
        sd_new_btn.setStyleSheet(
            "QPushButton { background: #2563eb; color: #ffffff; border: none; border-radius: 6px; padding: 4px 10px; font-size: 11px; font-weight: bold; } "
            "QPushButton:hover { background: #1d4ed8; }"
        )
        sd_new_btn.clicked.connect(self.new_chat_requested.emit)
        sd_top.addWidget(sd_new_btn)
        sd_layout.addLayout(sd_top)

        self._sessions_list = QtWidgets.QListWidget()
        self._sessions_list.setMaximumHeight(165)
        self._sessions_list.setStyleSheet(
            "QListWidget { background: #0f172a; color: #e2e8f0; border: 1px solid #1e293b; border-radius: 6px; font-size: 11px; outline: none; } "
            "QListWidget::item { padding: 6px 8px; border-bottom: 1px solid rgba(51,65,85,0.4); } "
            "QListWidget::item:selected { background: rgba(37, 99, 235, 0.35); color: #ffffff; border-left: 3px solid #38bdf8; } "
            "QListWidget::item:hover { background: rgba(51, 65, 85, 0.45); }"
        )
        self._sessions_list.itemDoubleClicked.connect(self._on_session_item_activated)
        sd_layout.addWidget(self._sessions_list)

        sd_actions = QtWidgets.QHBoxLayout()
        sd_actions.setSpacing(6)
        sd_open_btn = QtWidgets.QPushButton("Open")
        sd_open_btn.clicked.connect(self._on_open_selected_session)
        sd_rename_btn = QtWidgets.QPushButton("Rename")
        sd_rename_btn.clicked.connect(self._on_rename_selected_session)
        sd_del_btn = QtWidgets.QPushButton("Delete")
        sd_del_btn.setStyleSheet("QPushButton { color: #fca5a5; } QPushButton:hover { background: #7f1d1d; color: #ffffff; }")
        sd_del_btn.clicked.connect(self._on_delete_selected_session)
        sd_actions.addWidget(sd_open_btn)
        sd_actions.addWidget(sd_rename_btn)
        sd_actions.addStretch(1)
        sd_actions.addWidget(sd_del_btn)
        sd_layout.addLayout(sd_actions)
        root.addWidget(self._sessions_drawer)

        # Floating toast notification (e.g. "Code copied!")
        self._toast_lbl = QtWidgets.QLabel()
        self._toast_lbl.setStyleSheet(
            "background:rgba(37,99,235,0.94);color:#ffffff;font-size:11px;font-weight:bold;"
            "padding:4px 10px;border-radius:6px;border:1px solid #60a5fa;"
        )
        self._toast_lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._toast_lbl.setVisible(False)
        self._toast_timer = QtCore.QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(lambda: self._toast_lbl.setVisible(False))
        root.addWidget(self._toast_lbl)

        # Missing API key banner
        self._key_banner = QtWidgets.QFrame()
        self._key_banner.setStyleSheet(
            "QFrame{background:#451a03;border:1px solid #d97706;border-radius:8px;}"
            "QLabel{color:#fde68a;font-size:11px;border:none;background:transparent;}"
        )
        b_row = QtWidgets.QHBoxLayout(self._key_banner)
        b_row.setContentsMargins(8, 5, 8, 5)
        b_row.setSpacing(6)
        self._key_banner_lbl = QtWidgets.QLabel("API key not set.")
        self._key_banner_lbl.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        add_key_btn = QtWidgets.QPushButton("Add Key")
        add_key_btn.clicked.connect(self.settings_requested.emit)
        ollama_btn = QtWidgets.QPushButton("Free Ollama")
        ollama_btn.setToolTip("Use unlimited local Ollama models without any API key")
        ollama_btn.clicked.connect(lambda: self.provider_switch_requested.emit("ollama", ""))
        mock_btn = QtWidgets.QPushButton("Mock")
        mock_btn.clicked.connect(self.mock_mode_requested.emit)
        b_row.addWidget(self._key_banner_lbl, 1)
        b_row.addWidget(add_key_btn)
        b_row.addWidget(ollama_btn)
        b_row.addWidget(mock_btn)
        self._key_banner.setVisible(False)
        root.addWidget(self._key_banner)

        # Free quota / 429 fallback banner
        self._quota_banner = QtWidgets.QFrame()
        self._quota_banner.setStyleSheet(
            "QFrame{background:#172554;border:1px solid #3b82f6;border-radius:8px;}"
            "QLabel{color:#bfdbfe;font-size:11px;border:none;background:transparent;}"
        )
        q_col = QtWidgets.QVBoxLayout(self._quota_banner)
        q_col.setContentsMargins(8, 6, 8, 6)
        q_col.setSpacing(5)
        self._quota_lbl = QtWidgets.QLabel(
            "Rate limit or quota reached. Switch to a free option:"
        )
        q_btn_row = QtWidgets.QHBoxLayout()
        q_btn_row.setSpacing(5)
        q_ollama_btn = QtWidgets.QPushButton("Ollama (Free Local)")
        q_ollama_btn.clicked.connect(lambda: self._switch_from_quota("ollama", ""))
        q_lite_btn = QtWidgets.QPushButton("Flash-Lite (500/day)")
        q_lite_btn.clicked.connect(lambda: self._switch_from_quota("gemini", "gemini-3.5-flash-lite"))
        q_nvidia_btn = QtWidgets.QPushButton("NVIDIA NIM")
        q_nvidia_btn.clicked.connect(lambda: self._switch_from_quota("nvidia", ""))
        q_btn_row.addWidget(q_ollama_btn)
        q_btn_row.addWidget(q_lite_btn)
        q_btn_row.addWidget(q_nvidia_btn)
        q_col.addWidget(self._quota_lbl)
        q_col.addLayout(q_btn_row)
        self._quota_banner.setVisible(False)
        root.addWidget(self._quota_banner)

        # Disabled Web & API tools reminder banner
        self._tools_off_banner = QtWidgets.QFrame()
        self._tools_off_banner.setStyleSheet(
            "QFrame{background:#1e1b4b;border:1px solid #6366f1;border-radius:8px;}"
            "QLabel{color:#c7d2fe;font-size:11px;border:none;background:transparent;}"
        )
        t_row = QtWidgets.QHBoxLayout(self._tools_off_banner)
        t_row.setContentsMargins(8, 5, 8, 5)
        t_row.setSpacing(6)
        tools_off_lbl = QtWidgets.QLabel(
            "Web & API tools are OFF (Weather, Gold, News, Search)."
        )
        tools_off_lbl.setWordWrap(True)
        tools_off_lbl.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        turn_on_btn = QtWidgets.QPushButton("Turn On")
        turn_on_btn.clicked.connect(self.enable_web_tools_requested.emit)
        t_row.addWidget(tools_off_lbl, 1)
        t_row.addWidget(turn_on_btn)
        self._tools_off_banner.setVisible(False)
        root.addWidget(self._tools_off_banner)

        # Chat messages scroll area (wheel/auto-scroll active, scrollbars hidden)
        self._scroll = QtWidgets.QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._bubble_wheel_filter._scroll = self._scroll

        self._msg_container = QtWidgets.QWidget()
        self._msg_container.setStyleSheet("background: transparent;")
        self._msg_container.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.MinimumExpanding)
        self._msg_layout = QtWidgets.QVBoxLayout(self._msg_container)
        self._msg_layout.setSizeConstraint(QtWidgets.QLayout.SizeConstraint.SetMinimumSize)
        self._msg_layout.setContentsMargins(2, 4, 2, 12)
        self._msg_layout.setSpacing(8)
        self._msg_layout.addStretch(1)
        self._scroll.setWidget(self._msg_container)
        root.addWidget(self._scroll, 1)

        v_bar = self._scroll.verticalScrollBar()
        v_bar.rangeChanged.connect(self._on_scroll_range_changed)
        v_bar.valueChanged.connect(self._on_scroll_value_changed)

        self._scroll_timer = QtCore.QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.setInterval(10)
        self._scroll_timer.timeout.connect(self._do_scroll_to_bottom)

        self._render_timer = QtCore.QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(40)
        self._render_timer.timeout.connect(self._flush_streaming_markdown)

        # Quick suggestion chips (wrapping FlowLayout backed by custom_topics + Files)
        self._chips_host = QtWidgets.QWidget()
        self._chips_host.setStyleSheet("background: transparent;")
        self._chips_layout = FlowLayout(self._chips_host, margin=0, h_spacing=6, v_spacing=5)
        self._rebuild_topic_chips(self._config)
        root.addWidget(self._chips_host)

        # Attachment preview bar
        self._attachment_bar = QtWidgets.QWidget()
        self._attachment_bar.setVisible(False)
        self._attachment_bar.setStyleSheet(
            "QWidget { background: rgba(30, 41, 59, 0.95); border: 1px solid #38bdf8; border-radius: 6px; padding: 2px 6px; }"
        )
        att_layout = QtWidgets.QHBoxLayout(self._attachment_bar)
        att_layout.setContentsMargins(8, 3, 8, 3)
        att_layout.setSpacing(6)
        self._att_thumb_lbl = QtWidgets.QLabel("🖼️ Screenshot attached")
        self._att_thumb_lbl.setStyleSheet("color: #38bdf8; font-size: 11px; font-weight: bold; background: transparent; border: none;")
        att_layout.addWidget(self._att_thumb_lbl)
        att_layout.addStretch(1)
        clear_att_btn = QtWidgets.QPushButton("×")
        clear_att_btn.setFixedSize(20, 20)
        clear_att_btn.setToolTip("Remove attached screenshot")
        clear_att_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #ef4444; border: none; font-weight: bold; font-size: 14px; } "
            "QPushButton:hover { color: #f87171; }"
        )
        clear_att_btn.clicked.connect(self.clear_attached_screenshot)
        att_layout.addWidget(clear_att_btn)
        root.addWidget(self._attachment_bar)

        # Narration Player Bar (shown when narrating)
        self._narration_bar = QtWidgets.QFrame()
        self._narration_bar.setVisible(False)
        self._narration_bar.setStyleSheet(
            "QFrame { background: rgba(30, 41, 59, 0.96); border: 1px solid #3b82f6; border-radius: 8px; }"
        )
        nb_row = QtWidgets.QHBoxLayout(self._narration_bar)
        nb_row.setContentsMargins(8, 4, 8, 4)
        nb_row.setSpacing(6)
        self._narr_status_lbl = QtWidgets.QLabel("🔊 Narrating...")
        self._narr_status_lbl.setStyleSheet("color: #93c5fd; font-size: 11px; font-weight: bold; background: transparent; border: none;")
        nb_row.addWidget(self._narr_status_lbl, 1)

        self._narr_pause_btn = QtWidgets.QPushButton("⏸ Pause")
        self._narr_pause_btn.setStyleSheet(
            "QPushButton { background: #1d4ed8; color: #ffffff; border: none; border-radius: 5px; padding: 3px 9px; font-size: 11px; font-weight: bold; } "
            "QPushButton:hover { background: #2563eb; }"
        )
        self._narr_pause_btn.clicked.connect(self.narrate_pause_toggled.emit)
        nb_row.addWidget(self._narr_pause_btn)

        cur_spd = float(getattr(self._config, "tts_speed", 1.0) or 1.0)
        self._narr_speed_options = [0.85, 1.0, 1.25, 1.5]
        self._narr_speed = cur_spd if cur_spd in self._narr_speed_options else 1.0
        self._narr_speed_btn = QtWidgets.QPushButton(f"{self._narr_speed:.2g}x")
        self._narr_speed_btn.setToolTip("Cycle narration playback speed")
        self._narr_speed_btn.setStyleSheet(
            "QPushButton { background: #334155; color: #f8fafc; border: 1px solid #475569; border-radius: 5px; padding: 3px 8px; font-size: 11px; font-weight: bold; } "
            "QPushButton:hover { background: #475569; }"
        )
        self._narr_speed_btn.clicked.connect(self._cycle_narration_speed)
        nb_row.addWidget(self._narr_speed_btn)

        self._narr_stop_btn = QtWidgets.QPushButton("⏹ Stop")
        self._narr_stop_btn.setStyleSheet(
            "QPushButton { background: #b91c1c; color: #ffffff; border: none; border-radius: 5px; padding: 3px 9px; font-size: 11px; font-weight: bold; } "
            "QPushButton:hover { background: #dc2626; }"
        )
        self._narr_stop_btn.clicked.connect(self.narrate_stop_requested.emit)
        nb_row.addWidget(self._narr_stop_btn)
        root.addWidget(self._narration_bar)

        # Input row
        input_row = QtWidgets.QHBoxLayout()
        input_row.setSpacing(6)
        self._input = PromptInputBox()
        self._input.setFixedHeight(62)
        self._input.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._input.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._input.setPlaceholderText("Ask anything... (Enter to send, Shift+Enter newline)")
        self._input.submit_requested.connect(self._on_send_clicked)
        input_row.addWidget(self._input, 1)

        # Mic voice input button
        self._mic_btn = QtWidgets.QPushButton("🎙️")
        self._mic_btn.setFixedSize(36, 32)
        self._mic_btn.setToolTip("Voice Input (English / Tamil) — Ctrl+Shift+M")
        self._mic_btn.setStyleSheet(
            "QPushButton { background: #1e293b; color: #38bdf8; border: 1px solid #0284c7; border-radius: 8px; font-size: 14px; } "
            "QPushButton:hover { background: #0284c7; color: #ffffff; }"
        )
        self._mic_btn.clicked.connect(self.mic_toggled.emit)
        input_row.addWidget(self._mic_btn)

        # Snip camera button
        snip_cam_btn = QtWidgets.QPushButton("📸")
        snip_cam_btn.setFixedSize(36, 32)
        snip_cam_btn.setToolTip("Snip screen region & ask AI (Ctrl+Shift+S)")
        snip_cam_btn.setStyleSheet(
            "QPushButton { background: #1e293b; color: #a855f7; border: 1px solid #7e22ce; border-radius: 8px; font-size: 14px; } "
            "QPushButton:hover { background: #7e22ce; color: #ffffff; }"
        )
        snip_cam_btn.clicked.connect(self.snip_requested.emit)
        input_row.addWidget(snip_cam_btn)

        self._send_btn = QtWidgets.QPushButton("Send")
        self._send_btn.setObjectName("sendBtn")
        self._send_btn.clicked.connect(self._on_send_clicked)
        input_row.addWidget(self._send_btn)

        self._stop_btn = QtWidgets.QPushButton("Stop")
        self._stop_btn.setObjectName("stopBtn")
        self._stop_btn.setVisible(False)
        self._stop_btn.clicked.connect(self.stop_requested.emit)
        input_row.addWidget(self._stop_btn)
        root.addLayout(input_row)

        self.add_system_note("Click the character or press Ctrl+Shift+Space anytime to open this chat.")

    def _on_pin_toggled(self, checked: bool) -> None:
        self._pinned = checked
        self._pin_btn.setText("Pinned" if checked else "Pin")

    def _on_voice_toggled(self, checked: bool) -> None:
        self._voice_btn.setText("🔊" if checked else "🔇")
        self.voice_toggled.emit(checked)

    def _update_alexa_btn_style(self, active: bool) -> None:
        cname = getattr(self._config, "character_name", "Lumi") or "Lumi"
        if active:
            self._alexa_btn.setText("🟢")
            self._alexa_btn.setToolTip(f"Alexa Hands-Free Mode ON (Say 'Hey {cname}' or 'Alexa')")
            self._alexa_btn.setStyleSheet(
                "QPushButton { background: rgba(16, 185, 129, 0.25); color: #34d399; border: 1px solid #10b981; border-radius: 6px; }"
            )
        else:
            self._alexa_btn.setText("🎧")
            self._alexa_btn.setToolTip(f"Enable Alexa Hands-Free Mode (Say 'Hey {cname}')")
            self._alexa_btn.setStyleSheet("")

    def _on_alexa_btn_toggled(self, checked: bool) -> None:
        self._update_alexa_btn_style(checked)
        self.alexa_mode_toggled.emit(checked)

    def set_alexa_mode_checked(self, active: bool) -> None:
        self._alexa_btn.blockSignals(True)
        self._alexa_btn.setChecked(active)
        self._update_alexa_btn_style(active)
        self._alexa_btn.blockSignals(False)

    def _on_chats_drawer_toggled(self, checked: bool) -> None:
        self._sessions_drawer.setVisible(checked)
        if checked:
            self.session_search_changed.emit(self._session_search_edit.text())

    def close_chats_drawer(self) -> None:
        self._chats_btn.setChecked(False)
        self._sessions_drawer.setVisible(False)

    def populate_sessions(self, sessions: List[Any], active_id: str) -> None:
        self._sessions_list.clear()
        for meta in sessions:
            title = getattr(meta, "title", "Chat")
            cnt = getattr(meta, "message_count", 0)
            sid = getattr(meta, "id", "")
            prefix = "● " if sid == active_id else "  "
            item = QtWidgets.QListWidgetItem(f"{prefix}{title}  ({cnt} msgs)")
            item.setData(QtCore.Qt.ItemDataRole.UserRole, sid)
            item.setToolTip(getattr(meta, "preview", "") or title)
            self._sessions_list.addItem(item)
            if sid == active_id:
                self._sessions_list.setCurrentItem(item)

    def _selected_session_id(self) -> Optional[str]:
        item = self._sessions_list.currentItem()
        if item is None:
            return None
        return str(item.data(QtCore.Qt.ItemDataRole.UserRole) or "").strip() or None

    def _on_session_item_activated(self, item: QtWidgets.QListWidgetItem) -> None:
        sid = str(item.data(QtCore.Qt.ItemDataRole.UserRole) or "").strip()
        if sid:
            self.session_selected.emit(sid)
            self.close_chats_drawer()

    def _on_open_selected_session(self) -> None:
        sid = self._selected_session_id()
        if sid:
            self.session_selected.emit(sid)
            self.close_chats_drawer()

    def _on_rename_selected_session(self) -> None:
        sid = self._selected_session_id()
        if not sid:
            return
        cur_item = self._sessions_list.currentItem()
        cur_txt = cur_item.text().lstrip("● ").split("  (")[0] if cur_item else ""
        new_title, ok = QtWidgets.QInputDialog.getText(
            self, "Rename Chat", "New chat title:", text=cur_txt
        )
        if ok and new_title.strip():
            self.session_renamed.emit(sid, new_title.strip())

    def _on_delete_selected_session(self) -> None:
        sid = self._selected_session_id()
        if sid:
            self.session_deleted.emit(sid)

    def _cycle_narration_speed(self) -> None:
        opts = self._narr_speed_options
        try:
            idx = opts.index(self._narr_speed)
            self._narr_speed = opts[(idx + 1) % len(opts)]
        except ValueError:
            self._narr_speed = 1.0
        self._narr_speed_btn.setText(f"{self._narr_speed:.2g}x")
        self.narrate_speed_changed.emit(self._narr_speed)

    def set_narration_bar_state(self, active: bool, paused: bool = False) -> None:
        self._narration_bar.setVisible(active)
        if active:
            if paused:
                self._narr_status_lbl.setText("⏸ Narration Paused")
                self._narr_pause_btn.setText("▶ Resume")
            else:
                self._narr_status_lbl.setText("🔊 Narrating...")
                self._narr_pause_btn.setText("⏸ Pause")

    def set_mic_state(self, state: str) -> None:
        if state == "listening":
            self._mic_btn.setText("⏹")
            self._mic_btn.setToolTip("Stop recording & transcribe")
            self._mic_btn.setStyleSheet(
                "QPushButton { background: #dc2626; color: #ffffff; border: 1px solid #f87171; border-radius: 8px; font-size: 14px; font-weight: bold; } "
                "QPushButton:hover { background: #b91c1c; }"
            )
            self.set_status("Listening... Speak now")
        elif state == "transcribing":
            self._mic_btn.setText("⏳")
            self._mic_btn.setEnabled(False)
            self.set_status("Transcribing speech...")
        else:
            self._mic_btn.setEnabled(True)
            self._mic_btn.setText("🎙️")
            self._mic_btn.setToolTip("Voice Input (English / Tamil) — Ctrl+Shift+M")
            self._mic_btn.setStyleSheet(
                "QPushButton { background: #1e293b; color: #38bdf8; border: 1px solid #0284c7; border-radius: 8px; font-size: 14px; } "
                "QPushButton:hover { background: #0284c7; color: #ffffff; }"
            )
            self.set_status("Ready")

    def insert_transcribed_text(self, text: str, auto_send: bool = False) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        existing = self._input.toPlainText().strip()
        combined = f"{existing} {clean}".strip() if existing else clean
        self._input.setPlainText(combined)
        cursor = self._input.textCursor()
        cursor.movePosition(QtGui.QTextCursor.MoveOperation.End)
        self._input.setTextCursor(cursor)
        self._input.setFocus()
        if auto_send:
            self._on_send_clicked()

    def is_pinned(self) -> bool:
        return self._pinned

    def _switch_from_quota(self, provider: str, model: str) -> None:
        self._quota_banner.setVisible(False)
        self.provider_switch_requested.emit(provider, model)

    @staticmethod
    def _make_topic_pill(label: str, prompt: str, on_click, accent: bool = False, theme: Optional[UITheme] = None) -> QtWidgets.QPushButton:
        btn = QtWidgets.QPushButton(label)
        t = theme or get_ui_theme("deep_slate")
        if accent:
            btn.setStyleSheet(
                f"QPushButton{{background:{t.primary_gradient_start};color:#f8fafc;border:1px solid {t.accent_color};"
                "border-radius:12px;padding:3px 10px;font-size:11px;font-weight:700;}"
                f"QPushButton:hover{{background:{t.accent_hover};color:#ffffff;}}"
            )
        else:
            btn.setStyleSheet(
                f"QPushButton{{background:#162033;color:{t.accent_color};border:1px solid {t.card_border};"
                "border-radius:12px;padding:3px 9px;font-size:11px;font-weight:600;}"
                f"QPushButton:hover{{background:rgba(51,65,85,0.9);color:#ffffff;border-color:{t.accent_color};}}"
            )
        btn.clicked.connect(lambda _=False, p=prompt: on_click(p))
        return btn

    def _rebuild_topic_chips(self, config: CharacterConfig, force: bool = False) -> None:
        greeting_data = build_wake_greeting_data(config)
        theme = get_ui_theme(getattr(config, "ui_theme", "auto"), character_id=getattr(config, "character_id", "lumi"))
        sig = (
            tuple((t["label"], t["prompt"]) for t in greeting_data["topics"]),
            bool(config.enable_system_tools),
            theme.id,
        )
        if not force and getattr(self, "_chips_signature", None) == sig and self._files_chip is not None:
            self._files_chip.setVisible(bool(config.enable_system_tools))
            return
        self._chips_signature = sig
        self._chips_layout.clear_widgets()
        self._files_chip = None
        self._tasks_chip = None
        for topic in greeting_data["topics"]:
            self._chips_layout.addWidget(
                self._make_topic_pill(topic["label"], topic["prompt"], self._submit_text, theme=theme)
            )
        files_btn = self._make_topic_pill(
            "Files",
            "List all my PC drives and allowed folders.",
            self._submit_text,
            theme=theme,
        )
        files_btn.setVisible(bool(config.enable_system_tools))
        self._files_chip = files_btn
        self._chips_layout.addWidget(files_btn)

        tasks_btn = QtWidgets.QPushButton("📋 Tasks")
        tasks_btn.setStyleSheet(
            f"QPushButton{{background:rgba(30,41,59,0.85);color:{theme.accent_color};border:1px solid {theme.card_border};"
            "border-radius:12px;padding:3px 10px;font-size:11px;font-weight:700;}"
            f"QPushButton:hover{{background:rgba(51,65,85,0.95);color:#ffffff;border-color:{theme.accent_color};}}"
        )
        tasks_btn.clicked.connect(self.tasks_requested.emit)
        self._tasks_chip = tasks_btn
        self._chips_layout.addWidget(tasks_btn)

        pomo_btn = QtWidgets.QPushButton("🍅 Focus")
        pomo_btn.setStyleSheet(
            "QPushButton{background:rgba(30,41,59,0.85);color:#f59e0b;border:1px solid rgba(245,158,11,0.4);"
            "border-radius:12px;padding:3px 10px;font-size:11px;font-weight:700;}"
            "QPushButton:hover{background:rgba(245,158,11,0.25);color:#ffffff;border-color:#f59e0b;}"
        )
        pomo_btn.clicked.connect(self.pomodoro_requested.emit)
        self._chips_layout.addWidget(pomo_btn)

        snip_btn = QtWidgets.QPushButton("📸 Snip Screen")
        snip_btn.setStyleSheet(
            "QPushButton{background:rgba(30,41,59,0.85);color:#c084fc;border:1px solid rgba(192,132,252,0.4);"
            "border-radius:12px;padding:3px 10px;font-size:11px;font-weight:700;}"
            "QPushButton:hover{background:rgba(192,132,252,0.25);color:#ffffff;border-color:#c084fc;}"
        )
        snip_btn.clicked.connect(self.snip_requested.emit)
        self._chips_layout.addWidget(snip_btn)
        self._chips_host.updateGeometry()

    def apply_config(self, config: CharacterConfig) -> None:
        self._config = config
        theme = get_ui_theme(getattr(config, "ui_theme", "auto"), character_id=getattr(config, "character_id", "lumi"))
        self._frame.setStyleSheet(get_chat_frame_qss(theme))
        if hasattr(self, "_attachment_bar") and self._attachment_bar is not None:
            self._attachment_bar.setStyleSheet(
                f"QWidget {{ background: rgba(30, 41, 59, 0.95); border: 1px solid {theme.accent_color}; border-radius: 6px; padding: 2px 6px; }}"
            )
        if hasattr(self, "_att_thumb_lbl") and self._att_thumb_lbl is not None:
            self._att_thumb_lbl.setStyleSheet(f"color: {theme.accent_color}; font-size: 11px; font-weight: bold; background: transparent; border: none;")
        self._name_lbl.setText(config.character_name or "Lumi")
        model = config.model_name or chatbot.default_model_for_provider(config.provider)
        web_badge = "" if config.use_tools else " · Web/API OFF"
        if config.enable_system_tools and config.allow_all_user_folders:
            pc_badge = " · PC Control ON · All Drives"
        elif config.enable_system_tools:
            pc_badge = " · PC Control ON"
        else:
            pc_badge = ""
        self._status_lbl.setText(f"{config.provider} · {model}{web_badge}{pc_badge}")
        self._tools_off_banner.setVisible(not bool(config.use_tools))
        self._rebuild_topic_chips(config)
        self._avatar_lbl.setPixmap(draw_pet_pixmap(34, config.sprite_path, config.character_id))
        preset = get_character_preset(config.character_id)
        self._avatar_lbl.setStyleSheet(f"border-radius:18px;border:1.5px solid {preset.accent_color};padding:1px;background:#111827;")
        if hasattr(self, "_voice_btn"):
            en = bool(getattr(config, "tts_enabled", True))
            self._voice_btn.setChecked(en)
            self._voice_btn.setText("🔊" if en else "🔇")
        needs_key = chatbot.requires_api_key(config.provider) and not chatbot.resolve_api_key(config.provider)
        if hasattr(self, "_status_dot"):
            if needs_key:
                self._status_dot.setStyleSheet("border-radius:4px;background:#f59e0b;")
            else:
                self._status_dot.setStyleSheet("border-radius:4px;background:#22c55e;")
        if needs_key:
            self._key_banner_lbl.setText(f"API key not set for {config.provider}")
        self._key_banner.setVisible(needs_key)
        if config.provider != "gemini":
            self._quota_banner.setVisible(False)
        # Dynamically re-render welcome greeting card with new avatar's theme (stays at top index 0)
        if self._wake_card is not None and not getattr(self, "_wake_dismissed", False):
            gdata = getattr(self, "_greeting_data", None) or build_wake_greeting_data(config)
            has_briefing = bool(self._wake_briefing_browser and self._wake_briefing_browser.isVisible())
            self.show_wake_greeting(gdata, include_briefing_placeholder=has_briefing)
        # Dynamically refresh existing user message bubble styles to match new theme
        if hasattr(self, "_msg_layout"):
            for i in range(self._msg_layout.count()):
                item = self._msg_layout.itemAt(i)
                w = item.widget() if item else None
                if w is not None:
                    user_lbl = w.findChild(QtWidgets.QLabel, "userMsgBubble")
                    if user_lbl:
                        user_lbl.setStyleSheet(
                            f"background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {theme.user_bubble_start}, stop:1 {theme.user_bubble_end});"
                            "color: #ffffff; padding: 9px 13px; border-radius: 14px;"
                            "border-bottom-right-radius: 3px; font-size: 13px;"
                            f"border: 1px solid {theme.user_bubble_border};"
                        )

    def set_status(self, text: str) -> None:
        self._status_lbl.setText(text)

    def set_streaming(self, active: bool) -> None:
        self._send_btn.setVisible(not active)
        self._stop_btn.setVisible(active)
        theme = get_ui_theme(getattr(self._config, "ui_theme", "auto"), character_id=getattr(self._config, "character_id", "lumi"))
        if hasattr(self, "_status_dot"):
            if active:
                self._status_dot.setStyleSheet(f"border-radius:4px;background:{theme.accent_color};")
            else:
                needs_key = chatbot.requires_api_key(self._config.provider) and not chatbot.resolve_api_key(self._config.provider)
                if needs_key:
                    self._status_dot.setStyleSheet("border-radius:4px;background:#f59e0b;")
                else:
                    self._status_dot.setStyleSheet("border-radius:4px;background:#22c55e;")
        if not active:
            self.apply_config(self._config)

    def show_animated(self) -> None:
        """Show with smooth fade-in animation."""
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self.show()
        self.raise_()
        self.activateWindow()
        self.focus_input()
        if not hasattr(self, "_opacity_effect") or self._opacity_effect is None:
            self._opacity_effect = QtWidgets.QGraphicsOpacityEffect(self)
            self.setGraphicsEffect(self._opacity_effect)
        self._anim = QtCore.QPropertyAnimation(self._opacity_effect, b"opacity")
        self._anim.setDuration(160)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)
        self._anim.start()

    def hide_animated(self) -> None:
        """Hide with smooth fade-out animation."""
        if not self.isVisible():
            return
        if not hasattr(self, "_opacity_effect") or self._opacity_effect is None:
            self._opacity_effect = QtWidgets.QGraphicsOpacityEffect(self)
            self.setGraphicsEffect(self._opacity_effect)
        self._anim = QtCore.QPropertyAnimation(self._opacity_effect, b"opacity")
        self._anim.setDuration(130)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.setEasingCurve(QtCore.QEasingCurve.Type.InQuad)
        self._anim.finished.connect(
            lambda: self.hide() if (hasattr(self, "_opacity_effect") and self._opacity_effect.opacity() == 0.0) else None
        )
        self._anim.start()

    def show_passive(self) -> None:
        """Show the chat popup on startup/resume without stealing keyboard focus."""
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.show()
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, False)

    def focus_input(self) -> None:
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self.raise_()
        self.activateWindow()
        self._input.setFocus()

    def _remove_wake_card(self) -> None:
        if self._wake_card is not None:
            self._msg_layout.removeWidget(self._wake_card)
            self._wake_card.deleteLater()
            self._wake_card = None
        self._wake_briefing_browser = None

    def dismiss_wake_greeting(self) -> None:
        """Dismiss the wake greeting card and keep it closed for the current session."""
        self._wake_dismissed = True
        self._remove_wake_card()

    def reset_wake_dismissed(self) -> None:
        """Reset dismissed state so wake greeting can appear on next start / trigger."""
        self._wake_dismissed = False

    def show_wake_greeting(
        self,
        greeting_data: Dict[str, Any],
        include_briefing_placeholder: bool = False,
    ) -> None:
        """Render or refresh the interactive visual wake-up greeting card at the top of the chat."""
        if getattr(self, "_wake_dismissed", False) and not include_briefing_placeholder:
            return
        self._greeting_data = greeting_data
        self._remove_wake_card()

        theme = get_ui_theme(getattr(self._config, "ui_theme", "auto"), character_id=getattr(self._config, "character_id", "lumi"))

        card = QtWidgets.QFrame()
        card.setObjectName("wakeGreetingCard")
        card.setStyleSheet(
            f"#wakeGreetingCard{{background:{theme.card_bg};border:1.5px solid {theme.card_border};"
            "border-radius:12px;}"
        )
        col = QtWidgets.QVBoxLayout(card)
        col.setContentsMargins(11, 8, 11, 9)
        col.setSpacing(6)

        hdr_row = QtWidgets.QHBoxLayout()
        hdr_row.setContentsMargins(0, 0, 0, 0)
        hdr_row.setSpacing(6)

        title_lbl = QtWidgets.QLabel(str(greeting_data.get("headline") or "Hello! How can I assist you?"))
        title_lbl.setWordWrap(True)
        title_lbl.setStyleSheet("color:#f8fafc;font-size:13px;font-weight:700;background:transparent;")
        hdr_row.addWidget(title_lbl, 1)

        close_btn = QtWidgets.QPushButton("×")
        close_btn.setObjectName("wakeCloseBtn")
        close_btn.setFixedSize(22, 22)
        close_btn.setToolTip("Dismiss greeting")
        close_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(
            "QPushButton#wakeCloseBtn {"
            "  background: transparent; color: #94a3b8; border: none; font-size: 16px; font-weight: bold; padding: 0 0 2px 0;"
            "} "
            f"QPushButton#wakeCloseBtn:hover {{ color: #ffffff; background: rgba(255, 255, 255, 0.12); border-radius: 11px; }}"
        )
        close_btn.clicked.connect(self.dismiss_wake_greeting)
        hdr_row.addWidget(close_btn)
        col.addLayout(hdr_row)

        sub_lbl = QtWidgets.QLabel(str(greeting_data.get("question") or "Pick a topic or ask anything below:"))
        sub_lbl.setWordWrap(True)
        sub_lbl.setStyleSheet("color:#cbd5e1;font-size:12px;background:transparent;")
        col.addWidget(sub_lbl)

        pills_host = QtWidgets.QWidget()
        pills_host.setStyleSheet("background: transparent;")
        pills_flow = FlowLayout(pills_host, margin=0, h_spacing=6, v_spacing=5)
        for topic in greeting_data.get("topics") or []:
            pills_flow.addWidget(
                self._make_topic_pill(str(topic["label"]), str(topic["prompt"]), self._submit_text, theme=theme)
            )
        if self._config.enable_system_tools:
            pills_flow.addWidget(
                self._make_topic_pill(
                    "My Drives & Files",
                    "List all my PC drives and summarize my folders.",
                    self._submit_text,
                    theme=theme,
                )
            )
        briefing_btn = QtWidgets.QPushButton("Get Live Briefing")
        briefing_btn.setStyleSheet(
            f"QPushButton{{background:{theme.primary_gradient_start};color:#ffffff;border:1px solid {theme.accent_color};"
            "border-radius:12px;padding:3px 10px;font-size:11px;font-weight:700;}"
            f"QPushButton:hover{{background:{theme.accent_hover};color:#ffffff;}}"
        )
        briefing_btn.clicked.connect(self.briefing_requested.emit)
        pills_flow.addWidget(briefing_btn)
        col.addWidget(pills_host)

        briefing_browser = QtWidgets.QTextBrowser()
        briefing_browser.setOpenExternalLinks(True)
        briefing_browser.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        briefing_browser.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        briefing_browser.setWordWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        briefing_browser.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        briefing_browser.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        briefing_browser.setStyleSheet(
            f"QTextBrowser{{background:{theme.dialog_pane_bg};color:#e2e8f0;border:1px solid {theme.card_border};"
            "border-radius:8px;padding:6px 8px;font-size:12px;}"
        )
        briefing_browser.setVisible(False)
        if hasattr(self, "_bubble_wheel_filter") and self._bubble_wheel_filter:
            briefing_browser.viewport().installEventFilter(self._bubble_wheel_filter)
        col.addWidget(briefing_browser)

        self._wake_card = card
        self._wake_briefing_browser = briefing_browser
        self._msg_layout.insertWidget(0, card)
        if hasattr(self, "_wake_briefing_text") and self._wake_briefing_text:
            briefing_browser.setVisible(True)
            briefing_browser.setHtml(markdown_to_qt_html(self._wake_briefing_text))
            self._sync_browser_height(briefing_browser)
        elif include_briefing_placeholder:
            self.set_wake_briefing_loading()

    def set_wake_briefing_loading(self) -> None:
        if self._wake_briefing_browser is None:
            return
        self._wake_briefing_browser.setVisible(True)
        self._wake_briefing_browser.setHtml("<i>Fetching today's live briefing across your topics...</i>")
        self._sync_browser_height(self._wake_briefing_browser)
        self._scroll_to_bottom()

    def set_wake_briefing_markdown(self, markdown_text: str) -> None:
        self._wake_briefing_text = markdown_text
        if self._wake_briefing_browser is None:
            return
        self._wake_briefing_browser.setVisible(True)
        self._wake_briefing_browser.setHtml(markdown_to_qt_html(markdown_text))
        self._sync_browser_height(self._wake_briefing_browser)
        self._scroll_to_bottom()

    def clear_messages(self) -> None:
        self._render_timer.stop()
        while self._msg_layout.count() > 1:
            item = self._msg_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._wake_card = None
        self._wake_briefing_browser = None
        self._wake_briefing_text = None
        self._greeting_data = None
        self._streaming_bubble = None
        self._streaming_text = ""
        self._quota_banner.setVisible(False)
        self._wake_dismissed = False

    def add_system_note(self, text: str) -> None:
        lbl = QtWidgets.QLabel(text)
        lbl.setWordWrap(True)
        lbl.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet("color:#94a3b8;font-size:11px;padding:4px 8px;")
        self._insert_widget(lbl)

    def add_user_message(self, text: str) -> None:
        self._user_scrolled_up = False
        wrap = QtWidgets.QWidget()
        wrap.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Minimum)
        row = QtWidgets.QHBoxLayout(wrap)
        row.setContentsMargins(36, 0, 0, 0)
        row.addStretch(1)
        lbl = QtWidgets.QLabel(text)
        lbl.setObjectName("userMsgBubble")
        lbl.setWordWrap(True)
        lbl.setMaximumWidth(max(260, int(self.width() * 0.78)))
        lbl.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        theme = get_ui_theme(getattr(self._config, "ui_theme", "auto"), character_id=getattr(self._config, "character_id", "lumi"))
        lbl.setStyleSheet(
            f"background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {theme.user_bubble_start}, stop:1 {theme.user_bubble_end});"
            "color: #ffffff; padding: 9px 13px; border-radius: 14px;"
            "border-bottom-right-radius: 3px; font-size: 13px;"
            f"border: 1px solid {theme.user_bubble_border};"
        )
        if hasattr(self, "_bubble_wheel_filter") and self._bubble_wheel_filter:
            wrap.installEventFilter(self._bubble_wheel_filter)
            lbl.installEventFilter(self._bubble_wheel_filter)
        row.addWidget(lbl)
        self._insert_widget(wrap)

    def _create_assistant_action_bar(self, text: str) -> QtWidgets.QWidget:
        bar = QtWidgets.QWidget()
        bar.setStyleSheet("background: transparent;")
        row = QtWidgets.QHBoxLayout(bar)
        row.setContentsMargins(4, 0, 4, 4)
        row.setSpacing(6)
        row.addStretch(1)

        narrate_btn = QtWidgets.QPushButton("🔊 Narrate")
        narrate_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        narrate_btn.setToolTip("Read this response aloud completely using Edge-TTS")
        narrate_btn.setStyleSheet(
            "QPushButton { background: rgba(51, 65, 85, 0.6); color: #94a3b8; border: 1px solid rgba(71, 85, 105, 0.4); "
            "border-radius: 4px; padding: 2px 8px; font-size: 11px; font-weight: 500; } "
            "QPushButton:hover { background: rgba(59, 130, 246, 0.35); color: #60a5fa; border-color: #3b82f6; }"
        )
        narrate_btn.clicked.connect(lambda: self.narrate_requested.emit(text, narrate_btn))
        row.addWidget(narrate_btn)
        return bar

    def add_assistant_message(self, text: str) -> None:
        """Instantly append an assistant message bubble (used for restoring persistent chat history)."""
        clean = (text or "").strip()
        if not clean:
            return
        browser = QtWidgets.QTextBrowser()
        browser.setOpenExternalLinks(False)
        browser.anchorClicked.connect(self._on_browser_anchor_clicked)
        browser.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        browser.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        browser.setWordWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        browser.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        browser.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        browser.setStyleSheet(
            "QTextBrowser{background:rgba(30, 41, 59, 0.88);color:#f1f5f9;border:1px solid rgba(51, 65, 85, 0.7);"
            "border-radius:14px;border-bottom-left-radius:3px;padding:9px 12px;font-size:13px;}"
        )
        if hasattr(self, "_bubble_wheel_filter") and self._bubble_wheel_filter:
            browser.viewport().installEventFilter(self._bubble_wheel_filter)
        browser.setHtml(markdown_to_qt_html(clean))
        vw = self._scroll.viewport().width() if hasattr(self, "_scroll") else 350
        browser.document().setTextWidth(max(240, vw - 24) if vw > 50 else 350)
        self._insert_widget(browser)
        self._sync_browser_height(browser)
        self._insert_widget(self._create_assistant_action_bar(clean))

    def start_assistant_message(self) -> None:
        self._quota_banner.setVisible(False)
        self._streaming_text = ""
        browser = QtWidgets.QTextBrowser()
        browser.setOpenExternalLinks(False)
        browser.anchorClicked.connect(self._on_browser_anchor_clicked)
        browser.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        browser.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        browser.setWordWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        browser.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        browser.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        browser.setStyleSheet(
            "QTextBrowser{background:rgba(30, 41, 59, 0.88);color:#f1f5f9;border:1px solid rgba(51, 65, 85, 0.7);"
            "border-radius:14px;border-bottom-left-radius:3px;padding:9px 12px;font-size:13px;}"
        )
        if hasattr(self, "_bubble_wheel_filter") and self._bubble_wheel_filter:
            browser.viewport().installEventFilter(self._bubble_wheel_filter)
        preset = get_character_preset(self._config.character_id)
        accent = preset.accent_color
        browser.setHtml(
            f"<span style='color:{accent};font-size:14px;'>●</span> "
            f"<span style='color:{accent};font-size:14px;'>●</span> "
            f"<span style='color:{accent};font-size:14px;'>●</span> "
            f"<i style='color:#94a3b8;margin-left:6px;font-size:12px;'>Thinking...</i>"
        )
        vw = self._scroll.viewport().width() if hasattr(self, "_scroll") else 350
        browser.document().setTextWidth(max(240, vw - 24) if vw > 50 else 350)
        self._streaming_bubble = browser
        self._insert_widget(browser)
        self._sync_browser_height(browser)

    def _on_browser_anchor_clicked(self, url: QtCore.QUrl) -> None:
        url_str = url.toString()
        if url_str.startswith("copy:"):
            encoded = url_str[5:]
            try:
                raw = base64.b64decode(encoded.encode("ascii")).decode("utf-8")
                QtGui.QGuiApplication.clipboard().setText(raw)
                self.show_toast("Code copied to clipboard!")
            except Exception:
                pass
            return
        QtGui.QDesktopServices.openUrl(url)

    def show_toast(self, text: str, duration_ms: int = 2200) -> None:
        if hasattr(self, "_toast_lbl"):
            self._toast_lbl.setText(text)
            self._toast_lbl.setVisible(True)
            self._toast_timer.start(duration_ms)

    def _flush_streaming_markdown(self) -> None:
        if self._streaming_bubble is None:
            return
        self._streaming_bubble.setHtml(markdown_to_qt_html(self._streaming_text))
        self._sync_browser_height(self._streaming_bubble)
        self._scroll_to_bottom()

    def append_assistant_token(self, token: str) -> None:
        was_empty = not self._streaming_text
        if self._streaming_bubble is None:
            self.start_assistant_message()
        self._streaming_text += token
        if was_empty:
            self._flush_streaming_markdown()
        elif not self._render_timer.isActive():
            self._render_timer.start()

    def reset_streaming_preview(self, status_html: str = "<i>Working...</i>") -> None:
        self._render_timer.stop()
        self._streaming_text = ""
        if self._streaming_bubble is not None:
            self._streaming_bubble.setHtml(status_html)
            self._sync_browser_height(self._streaming_bubble)
            self._scroll_to_bottom()

    def finish_assistant_message(self, final_text: str) -> None:
        self._render_timer.stop()
        text_to_show = ""
        if self._streaming_bubble is not None:
            text_to_show = final_text or self._streaming_text
            if text_to_show:
                self._streaming_bubble.setHtml(markdown_to_qt_html(text_to_show))
                self._sync_browser_height(self._streaming_bubble)
        self._streaming_bubble = None
        self._streaming_text = ""
        if text_to_show:
            self._insert_widget(self._create_assistant_action_bar(text_to_show))
        self._scroll_to_bottom()

    def show_error(self, message: str) -> None:
        self._render_timer.stop()
        if self._streaming_bubble is not None:
            self._streaming_bubble.setHtml(
                f"<span style='color:#fca5a5;'><b>Error:</b> {html.escape(message)}</span>"
            )
            self._sync_browser_height(self._streaming_bubble)
            self._streaming_bubble = None
        else:
            self.add_system_note(f"Error: {message}")
        low = (message or "").lower()
        if "429" in low or "quota" in low or "rate limit" in low:
            self._quota_banner.setVisible(True)
        self._scroll_to_bottom()

    def _insert_widget(self, w: QtWidgets.QWidget) -> None:
        self._user_scrolled_up = False
        idx = max(0, self._msg_layout.count() - 1)
        self._msg_layout.insertWidget(idx, w)
        self._scroll_to_bottom()

    def _sync_browser_height(self, browser: QtWidgets.QTextBrowser) -> None:
        if not hasattr(self, "_scroll") or browser is None:
            return
        vw = self._scroll.viewport().width()
        inner_w = max(180, vw - 42) if vw > 60 else 280
        doc = browser.document()
        doc.setTextWidth(inner_w)
        layout_h = doc.documentLayout().documentSize().height()
        doc_h = int(layout_h) + 26
        browser.setFixedHeight(max(40, doc_h))

    def _sync_all_browser_heights(self) -> None:
        if not hasattr(self, "_scroll") or not hasattr(self, "_msg_layout"):
            return
        vw = self._scroll.viewport().width()
        inner_w = max(180, vw - 42) if vw > 60 else 280
        for i in range(self._msg_layout.count()):
            item = self._msg_layout.itemAt(i)
            w = item.widget() if item else None
            if isinstance(w, QtWidgets.QTextBrowser):
                w.document().setTextWidth(inner_w)
                layout_h = w.document().documentLayout().documentSize().height()
                doc_h = int(layout_h) + 26
                w.setFixedHeight(max(40, doc_h))

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._sync_all_browser_heights()
        if hasattr(self, "_size_grip") and self._size_grip:
            gw, gh = 14, 14
            self._size_grip.move(self.width() - gw - 3, self.height() - gh - 3)

    def _on_scroll_range_changed(self, min_val: int, max_val: int) -> None:
        if not getattr(self, "_user_scrolled_up", False):
            self._scroll.verticalScrollBar().setValue(max_val)

    def _on_scroll_value_changed(self, val: int) -> None:
        bar = self._scroll.verticalScrollBar()
        if bar.maximum() > 0:
            self._user_scrolled_up = (bar.maximum() - val) > 30
        else:
            self._user_scrolled_up = False

    def _scroll_to_bottom(self) -> None:
        self._scroll_timer.start()

    def _do_scroll_to_bottom(self) -> None:
        self._user_scrolled_up = False
        self._msg_layout.activate()
        bar = self._scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def attach_screenshot(self, b64_img: str) -> None:
        """Attach a captured screenshot to the next outgoing message."""
        self._attached_images = [b64_img]
        self._attachment_bar.setVisible(True)
        self._input.setFocus()
        if not self._input.toPlainText().strip():
            self._input.setPlaceholderText("Ask a question about this screen capture...")

    def clear_attached_screenshot(self) -> None:
        """Clear the attached screenshot."""
        self._attached_images.clear()
        self._attachment_bar.setVisible(False)
        self._input.setPlaceholderText("Ask anything... (Enter to send, Shift+Enter newline)")

    def _on_send_clicked(self) -> None:
        self._user_scrolled_up = False
        txt = self._input.toPlainText().strip()
        imgs = list(self._attached_images)
        if not txt and not imgs:
            return
        self.clear_attached_screenshot()
        self._input.clear()
        if imgs:
            self.send_message_with_images.emit(txt, imgs)
        else:
            self._submit_text(txt)

    def _submit_text(self, text: str) -> None:
        self._user_scrolled_up = False
        self.send_message.emit(text)

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton and self._header.geometry().contains(event.pos()):
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if self._drag_offset is not None and (event.buttons() & QtCore.Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        self._drag_offset = None
        super().mouseReleaseEvent(event)


# ============================================================
# CUSTOMIZE CHARACTER & PERSONA DIALOG
# ============================================================

_DARK_DIALOG_QSS = get_dialog_qss(get_ui_theme("deep_slate"))


_BUILTIN_API_FIELD_TABS: Tuple[Tuple[str, Tuple[Tuple[str, str, bool, str], ...]], ...] = (
    (
        "Weather, Maps && DB",
        (
            ("OPENWEATHER_API_KEY", "OpenWeather Key:", True, "Optional (free Open-Meteo works with no key)"),
            ("NEWSAPI_KEY", "NewsAPI.org Key:", True, "Optional (free Google News RSS works with no key)"),
            ("GOOGLE_MAPS_API_KEY", "Google Maps Key:", True, "Optional (Nominatim works with no key)"),
            ("SQLITE_DB_PATH", "SQLite DB Path:", False, "Path to local .db file (optional)"),
            ("DATABASE_API_URL", "Database REST URL:", False, "e.g. https://project.supabase.co/rest/v1"),
            ("DATABASE_API_KEY", "Database API Key:", True, "Bearer / apikey token for Database REST API"),
        ),
    ),
    (
        "Email && Calendar",
        (
            ("EMAIL_USER", "Email Address:", False, "e.g. your.name@gmail.com"),
            ("EMAIL_PASSWORD", "Email App Password:", True, "SMTP / IMAP password or Gmail App Password"),
            ("SMTP_HOST", "SMTP Host:", False, "Auto-detected for Gmail, or e.g. smtp.office365.com"),
            ("SMTP_PORT", "SMTP Port:", False, "Default 587 (or 465 for SSL)"),
            ("IMAP_HOST", "IMAP Host:", False, "Auto-detected for Gmail, or e.g. outlook.office365.com"),
            ("GOOGLE_CALENDAR_TOKEN", "Google Cal Token:", True, "OAuth Bearer token for Google Calendar API"),
            ("CALENDAR_ICS_URL", "Calendar .ics URL:", False, "Optional private iCal feed URL (read-only)"),
            ("CALENDAR_ICS_PATH", "Local .ics File:", False, "Optional path to local .ics calendar file"),
        ),
    ),
    (
        "Payments",
        (
            ("STRIPE_API_KEY", "Stripe Secret Key:", True, "sk_test_... or sk_live_..."),
            ("RAZORPAY_KEY_ID", "Razorpay Key ID:", True, "rzp_test_... or rzp_live_..."),
            ("RAZORPAY_KEY_SECRET", "Razorpay Secret:", True, "Razorpay API key secret"),
        ),
    ),
)


class BuiltInApisDialog(QtWidgets.QDialog):
    """Compact tabbed dialog for saving Weather/Maps/DB/Email/Calendar/Payment keys to .env."""

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Configure Built-in API Credentials (.env)")
        self.setMinimumSize(620, 420)
        self.resize(650, 460)
        self.setStyleSheet(_DARK_DIALOG_QSS)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        note = QtWidgets.QLabel(
            "Leave already configured password fields blank to keep existing keys. "
            "Secrets are saved locally to .env (never in JSON config files)."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color:#94a3b8;font-size:11px;font-weight:400;")
        layout.addWidget(note)

        self._edits: Dict[str, Tuple[QtWidgets.QLineEdit, bool]] = {}
        tabs = QtWidgets.QTabWidget()
        for tab_title, rows in _BUILTIN_API_FIELD_TABS:
            page = QtWidgets.QWidget()
            form = QtWidgets.QFormLayout(page)
            form.setContentsMargins(12, 12, 12, 10)
            form.setHorizontalSpacing(12)
            form.setVerticalSpacing(7)
            form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
            for env_key, label, is_secret, hint in rows:
                edit = QtWidgets.QLineEdit()
                existing = os.getenv(env_key, "").strip()
                if is_secret:
                    edit.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
                    edit.setPlaceholderText("Configured (leave blank to keep)" if existing else hint)
                else:
                    edit.setText(existing)
                    edit.setPlaceholderText(hint)
                self._edits[env_key] = (edit, is_secret)
                if env_key == "SQLITE_DB_PATH":
                    row_box = QtWidgets.QHBoxLayout()
                    row_box.setSpacing(6)
                    browse_btn = QtWidgets.QPushButton("Browse...")
                    browse_btn.clicked.connect(lambda _=False, e=edit: self._pick_db_file(e))
                    row_box.addWidget(edit, 1)
                    row_box.addWidget(browse_btn)
                    form.addRow(label, row_box)
                else:
                    form.addRow(label, edit)
            tabs.addTab(page, tab_title)
        layout.addWidget(tabs, 1)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Save | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        save_btn = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Save)
        if save_btn is not None:
            save_btn.setObjectName("primaryBtn")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _pick_db_file(self, target_edit: QtWidgets.QLineEdit) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Select SQLite Database", "", "SQLite Databases (*.db *.sqlite *.sqlite3);;All Files (*.*)"
        )
        if path:
            target_edit.setText(path)

    def save_to_env(self, env_path: Optional[Path] = None) -> int:
        saved = 0
        for env_key, (edit, is_secret) in self._edits.items():
            val = edit.text().strip()
            if val:
                if val != os.getenv(env_key, "").strip() or is_secret:
                    chatbot.save_env_key(env_key, val, env_path=env_path)
                    saved += 1
        return saved


class CustomApiEditorDialog(QtWidgets.QDialog):
    """Add or edit a user-registered custom / company internal REST API endpoint."""

    def __init__(
        self,
        endpoint: Optional[api_tools.CustomApiEndpoint] = None,
        parent: Optional[QtWidgets.QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Add / Edit Custom or Company Internal API")
        self.setMinimumSize(620, 500)
        self.resize(650, 540)
        self.setStyleSheet(_DARK_DIALOG_QSS)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        form = QtWidgets.QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(7)
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        self._template_combo = QtWidgets.QComboBox()
        self._template_combo.addItem("-- Load Quick Template (Optional) --")
        for key in api_tools.PRESET_TEMPLATES:
            self._template_combo.addItem(key)
        self._template_combo.currentTextChanged.connect(self._on_template_chosen)
        form.addRow("Quick Template:", self._template_combo)

        self._name_edit = QtWidgets.QLineEdit(endpoint.name if endpoint else "")
        self._name_edit.setPlaceholderText("e.g. Company HR Service")
        form.addRow("Display Name:", self._name_edit)

        self._id_edit = QtWidgets.QLineEdit(endpoint.id if endpoint else "")
        self._id_edit.setPlaceholderText("Unique ID e.g. company_hr (auto-generated if blank)")
        form.addRow("API ID:", self._id_edit)

        cat_method_row = QtWidgets.QHBoxLayout()
        cat_method_row.setSpacing(8)
        self._cat_combo = QtWidgets.QComboBox()
        self._cat_combo.addItems(list(api_tools.CUSTOM_API_CATEGORIES))
        if endpoint and endpoint.category in api_tools.CUSTOM_API_CATEGORIES:
            self._cat_combo.setCurrentText(endpoint.category)
        self._method_combo = QtWidgets.QComboBox()
        self._method_combo.addItems(["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"])
        if endpoint:
            self._method_combo.setCurrentText(endpoint.method)
        cat_method_row.addWidget(self._cat_combo, 2)
        cat_method_row.addWidget(QtWidgets.QLabel("Method:"))
        cat_method_row.addWidget(self._method_combo, 1)
        form.addRow("Category:", cat_method_row)

        self._base_url_edit = QtWidgets.QLineEdit(endpoint.base_url if endpoint else "")
        self._base_url_edit.setPlaceholderText("https://api.yourcompany.com/v1")
        form.addRow("Base URL:", self._base_url_edit)

        self._path_edit = QtWidgets.QLineEdit(endpoint.default_path if endpoint else "")
        self._path_edit.setPlaceholderText("/employees (optional default endpoint path)")
        form.addRow("Default Path:", self._path_edit)

        auth_row = QtWidgets.QHBoxLayout()
        auth_row.setSpacing(8)
        self._auth_combo = QtWidgets.QComboBox()
        self._auth_combo.addItems(list(api_tools.AUTH_TYPES))
        if endpoint:
            self._auth_combo.setCurrentText(endpoint.auth_type)
        self._auth_param_edit = QtWidgets.QLineEdit(endpoint.auth_param if endpoint else "")
        self._auth_param_edit.setPlaceholderText("Header/param e.g. Authorization or X-API-Key")
        auth_row.addWidget(self._auth_combo, 1)
        auth_row.addWidget(self._auth_param_edit, 2)
        form.addRow("Auth Type / Param:", auth_row)

        secret_row = QtWidgets.QHBoxLayout()
        secret_row.setSpacing(8)
        self._secret_name_edit = QtWidgets.QLineEdit(endpoint.env_secret_name if endpoint else "")
        self._secret_name_edit.setPlaceholderText(".env key name e.g. COMPANY_API_TOKEN")
        self._secret_val_edit = QtWidgets.QLineEdit()
        self._secret_val_edit.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        existing_secret = bool(endpoint and endpoint.env_secret_name and os.getenv(endpoint.env_secret_name))
        self._secret_val_edit.setPlaceholderText(
            "Configured in .env (blank keeps)" if existing_secret else "Paste token/key (optional)"
        )
        secret_row.addWidget(self._secret_name_edit, 1)
        secret_row.addWidget(self._secret_val_edit, 1)
        form.addRow(".env Key / Secret:", secret_row)

        self._confirm_combo = QtWidgets.QComboBox()
        self._confirm_combo.addItems(list(api_tools.CONFIRMATION_MODES))
        if endpoint:
            self._confirm_combo.setCurrentText(endpoint.confirmation_mode)
        form.addRow("Allow/Deny Rule:", self._confirm_combo)

        self._desc_edit = QtWidgets.QPlainTextEdit(endpoint.description if endpoint else "")
        self._desc_edit.setFixedHeight(74)
        self._desc_edit.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.WidgetWidth)
        self._desc_edit.setPlaceholderText(
            "Tell the AI what this API does, expected endpoint paths, query params, or JSON body fields."
        )
        form.addRow("AI Description:", self._desc_edit)

        self._enabled_chk = QtWidgets.QCheckBox("Enable this API endpoint for AI tool calls")
        self._enabled_chk.setChecked(endpoint.enabled if endpoint else True)
        form.addRow("", self._enabled_chk)
        layout.addLayout(form, 1)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Save | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        save_btn = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Save)
        if save_btn is not None:
            save_btn.setObjectName("primaryBtn")
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_template_chosen(self, label: str) -> None:
        tpl = api_tools.PRESET_TEMPLATES.get(label)
        if not tpl:
            return
        self._id_edit.setText(tpl.get("id", ""))
        self._name_edit.setText(tpl.get("name", ""))
        self._cat_combo.setCurrentText(tpl.get("category", "Custom"))
        self._method_combo.setCurrentText(tpl.get("method", "GET"))
        self._base_url_edit.setText(tpl.get("base_url", ""))
        self._path_edit.setText(tpl.get("default_path", ""))
        self._auth_combo.setCurrentText(tpl.get("auth_type", "none"))
        self._auth_param_edit.setText(tpl.get("auth_param", ""))
        self._secret_name_edit.setText(tpl.get("env_secret_name", ""))
        self._confirm_combo.setCurrentText(tpl.get("confirmation_mode", "auto"))
        self._desc_edit.setPlainText(tpl.get("description", ""))

    def _validate_and_accept(self) -> None:
        base_url = self._base_url_edit.text().strip()
        if not base_url.startswith(("http://", "https://")):
            QtWidgets.QMessageBox.warning(self, "Invalid URL", "Base URL must start with http:// or https://.")
            return
        if not self._name_edit.text().strip():
            QtWidgets.QMessageBox.warning(self, "Missing Name", "Please enter a display name for this API.")
            return
        self.accept()

    def build_endpoint(self) -> api_tools.CustomApiEndpoint:
        return api_tools.CustomApiEndpoint(
            id=self._id_edit.text().strip() or self._name_edit.text().strip(),
            name=self._name_edit.text().strip(),
            category=self._cat_combo.currentText(),
            description=self._desc_edit.toPlainText().strip(),
            base_url=self._base_url_edit.text().strip(),
            default_path=self._path_edit.text().strip(),
            method=self._method_combo.currentText(),
            auth_type=self._auth_combo.currentText(),
            auth_param=self._auth_param_edit.text().strip(),
            env_secret_name=self._secret_name_edit.text().strip(),
            confirmation_mode=self._confirm_combo.currentText(),
            enabled=self._enabled_chk.isChecked(),
        ).normalized()

    def save_secret_if_entered(self, env_path: Optional[Path] = None) -> bool:
        sec_name = self._secret_name_edit.text().strip()
        sec_val = self._secret_val_edit.text().strip()
        if sec_name and sec_val:
            chatbot.save_env_key(sec_name, sec_val, env_path=env_path)
            return True
        return False


class TopicEditorDialog(QtWidgets.QDialog):
    """Modal editor to add or customize a daily wake-up & quick-chip topic."""

    _KIND_CHOICES: Tuple[Tuple[str, str], ...] = (
        ("news", "News Headlines (Google News RSS / NewsAPI)"),
        ("cricket", "Live Cricket Scores & Match Updates (Cricbuzz)"),
        ("gold", "India Gold & Silver Rate"),
        ("weather", "Live Weather Forecast"),
        ("web_search", "Web Search (Tavily / DuckDuckGo)"),
        ("custom_prompt", "Custom AI Prompt"),
    )

    def __init__(
        self,
        topic: Optional[Dict[str, Any]] = None,
        parent: Optional[QtWidgets.QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Edit Topic" if topic else "Add Custom Topic")
        self.setMinimumWidth(440)
        self.setStyleSheet(_DARK_DIALOG_QSS)
        self._existing_id = str((topic or {}).get("id") or "").strip()

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        form = QtWidgets.QFormLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        self._label_edit = QtWidgets.QLineEdit(str((topic or {}).get("label") or ""))
        self._label_edit.setPlaceholderText("e.g., Tech Field, Cinema, Cricket, Stocks")
        form.addRow("Topic Label:", self._label_edit)

        self._kind_combo = QtWidgets.QComboBox()
        for kind_id, kind_label in self._KIND_CHOICES:
            self._kind_combo.addItem(kind_label, kind_id)
        cur_kind = str((topic or {}).get("kind") or "news")
        idx = self._kind_combo.findData(cur_kind)
        if idx >= 0:
            self._kind_combo.setCurrentIndex(idx)
        self._kind_combo.currentIndexChanged.connect(self._update_query_placeholder)
        form.addRow("Source / Type:", self._kind_combo)

        self._query_edit = QtWidgets.QLineEdit(str((topic or {}).get("query") or ""))
        form.addRow("Keyword / City:", self._query_edit)

        self._prompt_edit = QtWidgets.QPlainTextEdit(str((topic or {}).get("prompt") or ""))
        self._prompt_edit.setFixedHeight(72)
        self._prompt_edit.setPlaceholderText(
            "Optional custom question sent when clicked (supports {city}). Leave empty to auto-generate."
        )
        form.addRow("Click Prompt:", self._prompt_edit)

        self._enabled_chk = QtWidgets.QCheckBox("Show in wake-up greeting & quick chat chips")
        self._enabled_chk.setChecked(bool((topic or {}).get("enabled", True)))
        form.addRow("", self._enabled_chk)

        layout.addLayout(form)
        self._update_query_placeholder()

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        ok_btn = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        if ok_btn is not None:
            ok_btn.setObjectName("primaryBtn")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _update_query_placeholder(self) -> None:
        kind = str(self._kind_combo.currentData() or "news")
        placeholders = {
            "news": "e.g., technology AI software, cinema movies, cricket",
            "cricket": "Optional team or match query (blank = top live matches, or 'India', 'Australia', 'IPL')",
            "gold": "Optional note (uses live India gold & silver rates)",
            "weather": "Optional city override (blank = use default Weather City)",
            "web_search": "e.g., ISRO latest launch, Nifty 50 market today",
            "custom_prompt": "Optional keyword for live briefing web search",
        }
        self._query_edit.setPlaceholderText(placeholders.get(kind, "Keyword or query"))

    def _on_accept(self) -> None:
        if not self._label_edit.text().strip():
            QtWidgets.QMessageBox.warning(self, "Missing Label", "Please enter a topic label.")
            self._label_edit.setFocus()
            return
        self.accept()

    def build_topic(self) -> Dict[str, Any]:
        raw = {
            "id": self._existing_id,
            "label": self._label_edit.text().strip(),
            "kind": str(self._kind_combo.currentData() or "custom_prompt"),
            "query": self._query_edit.text().strip(),
            "prompt": self._prompt_edit.toPlainText().strip(),
            "enabled": self._enabled_chk.isChecked(),
        }
        return _normalize_topic_entry(raw) or {
            "id": "custom",
            "label": "Custom Topic",
            "kind": "custom_prompt",
            "query": "",
            "prompt": "",
            "enabled": True,
        }


class CharacterPreviewWidget(QtWidgets.QWidget):
    """Mini animated character preview that renders the live character at 30 FPS."""

    def __init__(self, character_id: str, size: int = 76, parent: Optional[QtWidgets.QWidget] = None):
        super().__init__(parent)
        self._character_id = character_id
        self._size = size
        self.setFixedSize(size, size)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._phase = 0.0
        self._blinking = False
        self._blink_ticks = random.randint(30, 90)
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start(33)

    def _on_tick(self) -> None:
        self._phase += 0.08
        self._blink_ticks -= 1
        if self._blink_ticks <= 0:
            if self._blinking:
                self._blinking = False
                self._blink_ticks = random.randint(60, 150)
            else:
                self._blinking = True
                self._blink_ticks = 4
        self.update()

    def set_character_id(self, character_id: str) -> None:
        self._character_id = character_id
        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        rect = QtCore.QRectF(2, 2, self._size - 4, self._size - 4)
        look_lx = math.sin(self._phase * 0.7) * 0.25
        look_ly = math.cos(self._phase * 0.5) * 0.15
        paint_animated_character(
            self._character_id,
            p,
            rect,
            phase=self._phase,
            state="idle",
            blinking=self._blinking,
            look_x=look_lx,
            look_y=look_ly,
        )
        p.end()


class AvatarGalleryDialog(QtWidgets.QDialog):
    """Visual gallery dialog for choosing animated character presets."""

    def __init__(
        self,
        parent: Optional[QtWidgets.QWidget] = None,
        current_character_id: str = "lumi",
        ui_theme: str = "auto",
    ):
        super().__init__(parent)
        self.setWindowTitle("Choose Animated Character Avatar")
        self.setMinimumSize(720, 520)
        self.resize(760, 560)
        self._theme = get_ui_theme(ui_theme, character_id=current_character_id)
        self.setStyleSheet(
            f"QDialog{{background:{self._theme.dialog_bg};color:#f8fafc;}}"
            "QLabel{{color:#f8fafc;}}"
            "QPushButton{{background:#1e293b;color:#f8fafc;border:1px solid #334155;border-radius:6px;padding:6px 14px;font-size:12px;}}"
            f"QPushButton:hover{{background:#334155;border-color:{self._theme.accent_color};}}"
            f"QPushButton:checked{{background:{self._theme.primary_gradient_start};border-color:{self._theme.accent_color};font-weight:bold;}}"
            "QScrollArea{{background:transparent;border:none;}}"
        )

        self._selected_id = current_character_id if current_character_id in CHARACTER_PRESETS else "lumi"
        self._cards: Dict[str, QtWidgets.QFrame] = {}
        self._category_buttons: Dict[str, QtWidgets.QPushButton] = {}
        self._current_category = "All"

        vbox = QtWidgets.QVBoxLayout(self)
        vbox.setContentsMargins(16, 14, 16, 14)
        vbox.setSpacing(12)

        # Header title
        header = QtWidgets.QHBoxLayout()
        title_lbl = QtWidgets.QLabel("Animated Character Avatar Gallery")
        title_lbl.setStyleSheet("font-size:16px;font-weight:bold;color:#38bdf8;")
        header.addWidget(title_lbl)
        header.addStretch(1)
        sub_lbl = QtWidgets.QLabel("Live interactive characters with animations, expressions & catchphrases")
        sub_lbl.setStyleSheet("font-size:12px;color:#94a3b8;")
        header.addWidget(sub_lbl)
        vbox.addLayout(header)

        # Category filter bar
        cat_bar = QtWidgets.QHBoxLayout()
        cat_bar.setSpacing(8)
        cat_bar.addWidget(QtWidgets.QLabel("Category:"))
        self._cat_btn_group = QtWidgets.QButtonGroup(self)
        for cat in list_character_categories():
            btn = QtWidgets.QPushButton(cat)
            btn.setCheckable(True)
            if cat == "All":
                btn.setChecked(True)
            btn.clicked.connect(lambda _=False, c=cat: self._filter_category(c))
            self._cat_btn_group.addButton(btn)
            self._category_buttons[cat] = btn
            cat_bar.addWidget(btn)
        cat_bar.addStretch(1)
        vbox.addLayout(cat_bar)

        # Scrollable grid of character cards
        scroll = QtWidgets.QScrollArea(self)
        scroll.setWidgetResizable(True)
        container = QtWidgets.QWidget()
        self._grid = QtWidgets.QGridLayout(container)
        self._grid.setContentsMargins(4, 4, 4, 4)
        self._grid.setSpacing(10)

        self._build_cards()
        scroll.setWidget(container)
        vbox.addWidget(scroll, 1)

        # Footer selection details & actions
        footer = QtWidgets.QHBoxLayout()
        footer.setSpacing(12)

        self._status_lbl = QtWidgets.QLabel()
        self._status_lbl.setStyleSheet("font-size:12px;color:#cbd5e1;")
        footer.addWidget(self._status_lbl, 1)

        self._persona_chk = QtWidgets.QCheckBox("Sync AI Persona to character personality")
        self._persona_chk.setChecked(True)
        self._persona_chk.setStyleSheet("color:#e2e8f0;font-size:12px;")
        footer.addWidget(self._persona_chk)

        cancel_btn = QtWidgets.QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)

        apply_btn = QtWidgets.QPushButton("Apply Character Avatar")
        apply_btn.setStyleSheet("background:#2563eb;color:#ffffff;font-weight:bold;padding:7px 18px;")
        apply_btn.clicked.connect(self.accept)
        footer.addWidget(apply_btn)

        vbox.addLayout(footer)
        self._update_selection_ui()

    def _build_cards(self) -> None:
        for c in self._cards.values():
            c.setParent(None)
            c.deleteLater()
        self._cards.clear()

        row = 0
        col = 0
        max_cols = 3

        for pid, preset in CHARACTER_PRESETS.items():
            if self._current_category != "All" and preset.category != self._current_category:
                continue

            card = QtWidgets.QFrame()
            card.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            card.setFixedSize(225, 175)
            card.setObjectName(f"card_{pid}")

            cvbox = QtWidgets.QVBoxLayout(card)
            cvbox.setContentsMargins(10, 10, 10, 10)
            cvbox.setSpacing(6)

            top_h = QtWidgets.QHBoxLayout()
            top_h.setSpacing(8)
            preview = CharacterPreviewWidget(pid, size=58, parent=card)
            top_h.addWidget(preview)

            meta_vbox = QtWidgets.QVBoxLayout()
            meta_vbox.setSpacing(2)
            name_lbl = QtWidgets.QLabel(preset.name)
            name_lbl.setStyleSheet(f"font-size:13px;font-weight:bold;color:{preset.accent_color};")
            meta_vbox.addWidget(name_lbl)

            cat_pill = QtWidgets.QLabel(preset.category)
            cat_pill.setStyleSheet("font-size:10px;color:#94a3b8;background:#1e293b;padding:2px 6px;border-radius:4px;")
            meta_vbox.addWidget(cat_pill)
            top_h.addLayout(meta_vbox, 1)
            cvbox.addLayout(top_h)

            if preset.theme_quote:
                quote_lbl = QtWidgets.QLabel(f'"{preset.theme_quote}"')
                quote_lbl.setWordWrap(True)
                quote_lbl.setStyleSheet("font-size:11px;font-style:italic;color:#38bdf8;")
                cvbox.addWidget(quote_lbl)

            desc_lbl = QtWidgets.QLabel(preset.description)
            desc_lbl.setWordWrap(True)
            desc_lbl.setStyleSheet("font-size:10px;color:#94a3b8;")
            cvbox.addWidget(desc_lbl, 1)

            card.mousePressEvent = lambda e, p_id=pid: self._on_card_clicked(p_id)

            self._grid.addWidget(card, row, col)
            self._cards[pid] = card

            col += 1
            if col >= max_cols:
                col = 0
                row += 1

    def _filter_category(self, cat: str) -> None:
        self._current_category = cat
        self._build_cards()
        self._update_selection_ui()

    def _on_card_clicked(self, pid: str) -> None:
        self._selected_id = pid
        self._update_selection_ui()

    def _update_selection_ui(self) -> None:
        selected_preset = get_character_preset(self._selected_id)
        for pid, card in self._cards.items():
            if pid == self._selected_id:
                card.setStyleSheet(
                    f"QFrame#card_{pid}{{background:#1e293b;border:2px solid {selected_preset.accent_color};border-radius:8px;}}"
                )
            else:
                card.setStyleSheet(
                    f"QFrame#card_{pid}{{background:#111827;border:1px solid #1f2937;border-radius:8px;}}"
                    f"QFrame#card_{pid}:hover{{background:#1e293b;border-color:#475569;}}"
                )

        self._status_lbl.setText(
            f"Selected: <b><font color='{selected_preset.accent_color}'>{selected_preset.name}</font></b> — {selected_preset.category}"
        )

    def get_selected_preset(self) -> Tuple[CharacterPreset, bool]:
        """Return (selected_preset, sync_persona)."""
        preset = get_character_preset(self._selected_id)
        sync_persona = self._persona_chk.isChecked()
        return preset, sync_persona


class SettingsDialog(QtWidgets.QDialog):
    preview_wake_requested = QtCore.Signal()

    def __init__(self, config: CharacterConfig, parent: Optional[QtWidgets.QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Customize Desktop Character")
        self.setMinimumSize(640, 540)
        screen = QtGui.QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else QtCore.QRect(0, 0, 1280, 800)
        target_w = min(720, max(640, avail.width() - 80))
        target_h = min(790, max(720, avail.height() - 40))
        self.resize(target_w, target_h)

        self._config = CharacterConfig(**asdict(config))
        self._selected_character_id = self._config.character_id
        self._theme = get_ui_theme(getattr(self._config, "ui_theme", "auto"), character_id=self._selected_character_id)
        self.setStyleSheet(get_dialog_qss(self._theme))
        self._topics_draft: List[Dict[str, Any]] = _resolved_topics(copy.deepcopy(self._config.custom_topics))
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        self._tabs = QtWidgets.QTabWidget()
        self._tabs.addTab(self._build_character_tab(), "Character")
        self._tabs.addTab(self._build_ai_keys_tab(), "AI && API Keys")
        self._tabs.addTab(self._build_pc_files_tab(), "PC && Files")
        self._tabs.addTab(self._build_apis_tab(), "APIs && Tools")
        self._tabs.addTab(self._build_wake_topics_tab(), "Wake-Up && Topics")
        self._tabs.addTab(self._build_memory_tab(), "🧠 Memory")
        layout.addWidget(self._tabs, 1)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Save | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        save_btn = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Save)
        if save_btn is not None:
            save_btn.setObjectName("primaryBtn")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @staticmethod
    def _create_form_card(title: str, vertical_spacing: int = 6) -> tuple[QtWidgets.QGroupBox, QtWidgets.QFormLayout]:
        box = QtWidgets.QGroupBox(title)
        form = QtWidgets.QFormLayout(box)
        form.setContentsMargins(6, 4, 6, 4)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(vertical_spacing)
        form.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        return box, form

    @staticmethod
    def _add_option_with_hint(
        parent_layout: QtWidgets.QVBoxLayout,
        checkbox: QtWidgets.QCheckBox,
        hint_text: str,
    ) -> None:
        parent_layout.addWidget(checkbox)
        hint = QtWidgets.QLabel(hint_text)
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#94a3b8;font-size:11px;font-weight:400;margin-left:22px;margin-bottom:2px;")
        parent_layout.addWidget(hint)

    def _build_character_tab(self) -> QtWidgets.QWidget:
        tab = QtWidgets.QWidget()
        vbox = QtWidgets.QVBoxLayout(tab)
        vbox.setContentsMargins(12, 10, 12, 10)
        vbox.setSpacing(10)

        persona_box, persona_form = self._create_form_card("Persona && Behavior")
        self._name_edit = QtWidgets.QLineEdit(self._config.character_name)
        persona_form.addRow("Character Name:", self._name_edit)

        self._preset_combo = QtWidgets.QComboBox()
        self._preset_combo.addItem("-- Apply Persona Preset --")
        for key in PERSONA_PRESETS:
            self._preset_combo.addItem(key)
        self._preset_combo.currentTextChanged.connect(self._on_preset_selected)
        persona_form.addRow("Persona Preset:", self._preset_combo)

        self._persona_edit = QtWidgets.QPlainTextEdit(self._config.personality_prompt)
        self._persona_edit.setFixedHeight(96)
        self._persona_edit.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.WidgetWidth)
        persona_form.addRow("Personality Prompt:", self._persona_edit)
        vbox.addWidget(persona_box)

        look_box, look_form = self._create_form_card("Appearance && Startup")
        char_row = QtWidgets.QHBoxLayout()
        char_row.setSpacing(8)
        self._current_char_lbl = QtWidgets.QLabel()
        self._update_char_preset_label()
        gallery_btn = QtWidgets.QPushButton("Choose Character Avatar (Gallery)...")
        gallery_btn.setStyleSheet("background:#2563eb;color:#ffffff;font-weight:bold;padding:5px 12px;")
        gallery_btn.clicked.connect(self._open_avatar_gallery)
        char_row.addWidget(self._current_char_lbl, 1)
        char_row.addWidget(gallery_btn)
        look_form.addRow("Character Avatar:", char_row)

        sprite_row = QtWidgets.QHBoxLayout()
        sprite_row.setSpacing(6)
        self._sprite_edit = QtWidgets.QLineEdit(self._config.sprite_path)
        self._sprite_edit.setPlaceholderText("Leave empty for built-in cute animated pet")
        self._sprite_edit.textChanged.connect(lambda _: self._update_char_preset_label())
        browse_btn = QtWidgets.QPushButton("Browse...")
        browse_btn.clicked.connect(self._browse_sprite)
        reset_sprite_btn = QtWidgets.QPushButton("Default Pet")
        reset_sprite_btn.clicked.connect(lambda: self._sprite_edit.setText(""))
        sprite_row.addWidget(self._sprite_edit, 1)
        sprite_row.addWidget(browse_btn)
        sprite_row.addWidget(reset_sprite_btn)
        look_form.addRow("Custom Image / GIF:", sprite_row)

        size_row = QtWidgets.QHBoxLayout()
        size_row.setSpacing(8)
        init_size = max(40, min(250, int(self._config.character_size)))
        self._size_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self._size_slider.setRange(40, 250)
        self._size_slider.setValue(init_size)
        self._size_spin = QtWidgets.QSpinBox()
        self._size_spin.setRange(40, 250)
        self._size_spin.setSingleStep(5)
        self._size_spin.setValue(init_size)
        self._size_spin.setSuffix(" px")
        self._size_spin.setMinimumWidth(82)
        self._size_slider.valueChanged.connect(self._size_spin.setValue)
        self._size_spin.valueChanged.connect(self._size_slider.setValue)
        size_row.addWidget(self._size_slider, 1)
        size_row.addWidget(self._size_spin)
        look_form.addRow("Character Size:", size_row)

        theme_row = QtWidgets.QHBoxLayout()
        theme_row.setSpacing(8)
        self._theme_combo = QtWidgets.QComboBox()
        self._theme_combo.setView(QtWidgets.QListView())
        cur_preset = get_character_preset(self._selected_character_id)
        self._theme_combo.addItem(f"✨ Auto (Match Avatar: {cur_preset.name})", "auto")
        for tid, tobj in UI_THEMES.items():
            self._theme_combo.addItem(tobj.name, tid)
        cur_theme = getattr(self._config, "ui_theme", "auto")
        idx = self._theme_combo.findData(cur_theme)
        if idx >= 0:
            self._theme_combo.setCurrentIndex(idx)
        else:
            self._theme_combo.setCurrentIndex(0)
        self._theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        theme_row.addWidget(self._theme_combo, 1)
        look_form.addRow("UI Theme Accent:", theme_row)

        self._initial_startup = is_startup_enabled()
        self._startup_chk = QtWidgets.QCheckBox("Launch automatically when Windows starts")
        self._startup_chk.setChecked(self._initial_startup)
        if sys.platform != "win32":
            self._startup_chk.setEnabled(False)
        look_form.addRow("", self._startup_chk)
        vbox.addWidget(look_box)
        vbox.addStretch(1)
        return tab

    def _build_ai_keys_tab(self) -> QtWidgets.QWidget:
        tab = QtWidgets.QWidget()
        vbox = QtWidgets.QVBoxLayout(tab)
        vbox.setContentsMargins(12, 8, 12, 8)
        vbox.setSpacing(8)

        ai_box, ai_form = self._create_form_card("AI Provider && Model", vertical_spacing=6)
        self._provider_combo = QtWidgets.QComboBox()
        self._provider_combo.addItems(list(chatbot.PROVIDER_SPECS.keys()))
        self._provider_combo.setCurrentText(self._config.provider)
        self._provider_combo.currentTextChanged.connect(self._on_provider_changed)
        ai_form.addRow("AI Provider:", self._provider_combo)

        model_row = QtWidgets.QHBoxLayout()
        model_row.setSpacing(6)
        self._model_combo = QtWidgets.QComboBox()
        self._model_combo.setEditable(True)
        self._model_combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._model_combo.setMinimumContentsLength(18)
        initial_model = chatbot.normalize_model_for_provider(self._config.provider, self._config.model_name)
        self._populate_models(self._config.provider, selected_model=initial_model, query_live=False)
        refresh_models_btn = QtWidgets.QPushButton("Refresh")
        refresh_models_btn.setToolTip("Fetch currently active models for this provider")
        refresh_models_btn.clicked.connect(self._on_refresh_models)
        model_row.addWidget(self._model_combo, 1)
        model_row.addWidget(refresh_models_btn)
        ai_form.addRow("Model ID:", model_row)

        self._provider_hint_lbl = QtWidgets.QLabel()
        self._provider_hint_lbl.setWordWrap(True)
        self._provider_hint_lbl.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.MinimumExpanding,
        )
        self._provider_hint_lbl.setMinimumHeight(34)
        self._provider_hint_lbl.setStyleSheet("color:#94a3b8;font-size:11px;font-weight:400;padding:2px 0;")
        ai_form.addRow("", self._provider_hint_lbl)
        self._refresh_provider_hint(self._config.provider)

        self._thinking_combo = QtWidgets.QComboBox()
        self._thinking_combo.addItems(["LOW", "MEDIUM", "HIGH"])
        self._thinking_combo.setCurrentText(self._config.thinking_level)
        ai_form.addRow("Gemini Thinking:", self._thinking_combo)

        self._tools_chk = QtWidgets.QCheckBox("Enable Web && API Tools (Live Weather, Gold, News, Search, APIs)")
        self._tools_chk.setChecked(self._config.use_tools)
        ai_form.addRow("", self._tools_chk)
        vbox.addWidget(ai_box)

        keys_box = QtWidgets.QGroupBox("API Keys (saved locally to .env)")
        keys_grid = QtWidgets.QGridLayout(keys_box)
        keys_grid.setContentsMargins(8, 6, 8, 6)
        keys_grid.setHorizontalSpacing(10)
        keys_grid.setVerticalSpacing(5)
        keys_grid.setColumnStretch(1, 1)
        keys_grid.setColumnStretch(3, 1)
        key_specs = (
            ("_gemini_key_edit", "Gemini Key:", chatbot.resolve_api_key("gemini"), "GEMINI_API_KEY"),
            ("_openai_key_edit", "OpenAI Key:", chatbot.resolve_api_key("openai"), "OPENAI_API_KEY (sk-...)"),
            ("_deepseek_key_edit", "DeepSeek Key:", chatbot.resolve_api_key("deepseek"), "DEEPSEEK_API_KEY (sk-...)"),
            ("_groq_key_edit", "Groq Key:", chatbot.resolve_api_key("groq"), "GROQ_API_KEY (gsk_...)"),
            ("_grok_key_edit", "Grok (xAI):", chatbot.resolve_api_key("grok"), "GROK_API_KEY (xai-...)"),
            ("_nvidia_key_edit", "NVIDIA Key:", chatbot.resolve_api_key("nvidia"), "NVIDIA_API_KEY"),
            ("_tavily_key_edit", "Tavily Key:", os.getenv("TAVILY_API_KEY"), "TAVILY_API_KEY (tvly-...)"),
        )
        for idx, (attr_name, label, existing_val, empty_hint) in enumerate(key_specs):
            edit = QtWidgets.QLineEdit()
            edit.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
            edit.setMinimumWidth(135)
            edit.setPlaceholderText("Configured (blank = keep)" if existing_val else empty_hint)
            setattr(self, attr_name, edit)
            r, col_pair = divmod(idx, 2)
            lbl = QtWidgets.QLabel(label)
            keys_grid.addWidget(lbl, r, col_pair * 2)
            keys_grid.addWidget(edit, r, col_pair * 2 + 1)
        saved_hint = QtWidgets.QLabel("Masked locally · only entered keys are updated")
        saved_hint.setStyleSheet("color:#94a3b8;font-size:11px;font-weight:400;")
        keys_grid.addWidget(saved_hint, 3, 2, 1, 2)
        vbox.addWidget(keys_box)
        vbox.addStretch(1)
        return tab

    def _build_pc_files_tab(self) -> QtWidgets.QWidget:
        tab = QtWidgets.QWidget()
        vbox = QtWidgets.QVBoxLayout(tab)
        vbox.setContentsMargins(12, 10, 12, 10)
        vbox.setSpacing(10)

        perm_box = QtWidgets.QGroupBox("Permissions && Safety")
        perm_layout = QtWidgets.QVBoxLayout(perm_box)
        perm_layout.setContentsMargins(8, 6, 8, 6)
        perm_layout.setSpacing(6)

        self._sys_tools_chk = QtWidgets.QCheckBox("Enable PC && File Control Tools")
        self._sys_tools_chk.setChecked(self._config.enable_system_tools)
        self._add_option_with_hint(
            perm_layout,
            self._sys_tools_chk,
            "Search files, check folder sizes, read/create/copy/move items, inspect Recycle Bin, "
            "clipboard actions, and open or close running apps.",
        )

        self._confirm_launch_chk = QtWidgets.QCheckBox("Ask Allow/Deny confirmation before opening apps")
        self._confirm_launch_chk.setChecked(self._config.confirm_app_launch)
        self._add_option_with_hint(
            perm_layout,
            self._confirm_launch_chk,
            "Recycle Bin deletes, moves/renames, overwrites, and closing running apps always ask Allow / Deny.",
        )

        self._all_folders_chk = QtWidgets.QCheckBox("Control All Drives (Full PC Access)")
        self._all_folders_chk.setChecked(self._config.allow_all_user_folders)
        self._add_option_with_hint(
            perm_layout,
            self._all_folders_chk,
            "Access C:\\, D:\\, K:\\, etc. beyond Allowed Folders. Windows OS dirs, protected apps, "
            "and .env / .git folders stay blocked.",
        )
        vbox.addWidget(perm_box)

        folders_box = QtWidgets.QGroupBox("Allowed Folders Whitelist")
        folders_layout = QtWidgets.QVBoxLayout(folders_box)
        folders_layout.setContentsMargins(8, 6, 8, 6)
        folders_layout.setSpacing(6)

        folders_hint = QtWidgets.QLabel(
            "Active when Control All Drives is unchecked (one folder path or drive root per line):"
        )
        folders_hint.setWordWrap(True)
        folders_hint.setStyleSheet("color:#94a3b8;font-size:11px;font-weight:400;")
        folders_layout.addWidget(folders_hint)

        self._allowed_dirs_edit = QtWidgets.QPlainTextEdit(
            "\n".join(self._config.allowed_folders or system_tools.default_allowed_dir_strings())
        )
        self._allowed_dirs_edit.setMinimumHeight(104)
        self._allowed_dirs_edit.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.WidgetWidth)
        self._allowed_dirs_edit.setPlaceholderText("One allowed folder or drive root per line")
        folders_layout.addWidget(self._allowed_dirs_edit, 1)

        folder_btns = QtWidgets.QHBoxLayout()
        folder_btns.setSpacing(8)
        add_dir_btn = QtWidgets.QPushButton("Add Folder...")
        add_dir_btn.clicked.connect(self._browse_allowed_folder)
        add_drives_btn = QtWidgets.QPushButton("Add All Drives")
        add_drives_btn.setToolTip("Add every ready drive root (C:\\, D:\\, K:\\, etc.) to Allowed Folders")
        add_drives_btn.clicked.connect(self._add_all_drives)
        folder_btns.addWidget(add_dir_btn)
        folder_btns.addWidget(add_drives_btn)
        folder_btns.addStretch(1)
        folders_layout.addLayout(folder_btns)
        vbox.addWidget(folders_box, 1)
        return tab

    def _sync_tools_checkboxes(self, source: QtWidgets.QCheckBox, checked: bool) -> None:
        other = self._apis_tools_chk if source is self._tools_chk else self._tools_chk
        if other.isChecked() != checked:
            other.blockSignals(True)
            other.setChecked(checked)
            other.blockSignals(False)

    def _build_apis_tab(self) -> QtWidgets.QWidget:
        tab = QtWidgets.QWidget()
        vbox = QtWidgets.QVBoxLayout(tab)
        vbox.setContentsMargins(12, 10, 12, 10)
        vbox.setSpacing(10)

        self._apis_tools_chk = QtWidgets.QCheckBox(
            "Enable Web && API Tools (Weather, Search, Gold, News, Maps, DB, Custom APIs)"
        )
        self._apis_tools_chk.setChecked(self._tools_chk.isChecked())
        self._tools_chk.toggled.connect(lambda c: self._sync_tools_checkboxes(self._tools_chk, c))
        self._apis_tools_chk.toggled.connect(lambda c: self._sync_tools_checkboxes(self._apis_tools_chk, c))
        vbox.addWidget(self._apis_tools_chk)

        custom_box = QtWidgets.QGroupBox("Custom && Company Internal APIs (custom_apis.json)")
        custom_layout = QtWidgets.QVBoxLayout(custom_box)
        custom_layout.setContentsMargins(8, 6, 8, 6)
        custom_layout.setSpacing(6)

        custom_hint = QtWidgets.QLabel(
            "Register any internal company endpoint, webhook, or third-party REST API. "
            "Read-only GET calls run automatically; POST/PUT/DELETE ask Allow / Deny."
        )
        custom_hint.setWordWrap(True)
        custom_hint.setStyleSheet("color:#94a3b8;font-size:11px;font-weight:400;")
        custom_layout.addWidget(custom_hint)

        self._custom_apis_list = QtWidgets.QListWidget()
        self._custom_apis_list.setMinimumHeight(145)
        self._custom_apis_list.itemDoubleClicked.connect(lambda _item: self._edit_custom_api())
        custom_layout.addWidget(self._custom_apis_list, 1)

        api_btns = QtWidgets.QHBoxLayout()
        api_btns.setSpacing(6)
        add_btn = QtWidgets.QPushButton("Add Custom API...")
        add_btn.clicked.connect(self._add_custom_api)
        edit_btn = QtWidgets.QPushButton("Edit...")
        edit_btn.clicked.connect(self._edit_custom_api)
        del_btn = QtWidgets.QPushButton("Remove")
        del_btn.clicked.connect(self._delete_custom_api)
        test_btn = QtWidgets.QPushButton("Test Call")
        test_btn.clicked.connect(self._test_custom_api)
        api_btns.addWidget(add_btn)
        api_btns.addWidget(edit_btn)
        api_btns.addWidget(del_btn)
        api_btns.addWidget(test_btn)
        api_btns.addStretch(1)
        custom_layout.addLayout(api_btns)
        vbox.addWidget(custom_box, 1)

        builtin_box = QtWidgets.QGroupBox("Built-in Service Connectors")
        builtin_layout = QtWidgets.QVBoxLayout(builtin_box)
        builtin_layout.setContentsMargins(8, 6, 8, 6)
        builtin_layout.setSpacing(6)

        free_lbl = QtWidgets.QLabel(
            "Work free with zero keys: Live Weather (Open-Meteo), Web Search fallback (DuckDuckGo), "
            "Latest News (RSS), Places/Geocode (OpenStreetMap), and local SQLite."
        )
        free_lbl.setWordWrap(True)
        free_lbl.setStyleSheet("color:#94a3b8;font-size:11px;font-weight:400;")
        builtin_layout.addWidget(free_lbl)

        self._builtin_status_lbl = QtWidgets.QLabel()
        self._builtin_status_lbl.setWordWrap(True)
        self._builtin_status_lbl.setStyleSheet("color:#cbd5e1;font-size:11px;font-weight:600;")
        builtin_layout.addWidget(self._builtin_status_lbl)

        cred_row = QtWidgets.QHBoxLayout()
        cred_btn = QtWidgets.QPushButton("Configure API Credentials (Maps, DB, Email, Calendar, Payments)...")
        cred_btn.clicked.connect(self._open_builtin_credentials)
        cred_row.addWidget(cred_btn)
        cred_row.addStretch(1)
        builtin_layout.addLayout(cred_row)
        vbox.addWidget(builtin_box)

        self._refresh_custom_apis_list()
        self._refresh_builtin_status()
        return tab

    def _build_wake_topics_tab(self) -> QtWidgets.QWidget:
        tab = QtWidgets.QWidget()
        vbox = QtWidgets.QVBoxLayout(tab)
        vbox.setContentsMargins(12, 8, 12, 8)
        vbox.setSpacing(8)

        wake_box = QtWidgets.QGroupBox("Wake-Up Greeting && Schedule")
        wake_layout = QtWidgets.QVBoxLayout(wake_box)
        wake_layout.setContentsMargins(8, 6, 8, 6)
        wake_layout.setSpacing(5)

        self._wake_enabled_chk = QtWidgets.QCheckBox("Greet me automatically when Lumi starts or wakes up")
        self._wake_enabled_chk.setChecked(bool(self._config.wake_greeting_enabled))
        wake_layout.addWidget(self._wake_enabled_chk)

        self._wake_open_chat_chk = QtWidgets.QCheckBox(
            "Also open interactive Chat Popup on startup (without stealing focus)"
        )
        self._wake_open_chat_chk.setChecked(bool(self._config.wake_open_chat))
        wake_layout.addWidget(self._wake_open_chat_chk)

        self._wake_resume_chk = QtWidgets.QCheckBox(
            "Greet me again when Windows wakes from Sleep / Hibernate"
        )
        self._wake_resume_chk.setChecked(bool(self._config.wake_on_system_resume))
        wake_layout.addWidget(self._wake_resume_chk)

        self._wake_briefing_chk = QtWidgets.QCheckBox(
            "Auto-fetch live headlines, weather & gold rate at wake-up (runs in background)"
        )
        self._wake_briefing_chk.setChecked(bool(self._config.wake_auto_fetch_briefing))
        wake_layout.addWidget(self._wake_briefing_chk)

        self._alert_sound_chk = QtWidgets.QCheckBox(
            "Play audio chimes for Alarms & Reminders"
        )
        self._alert_sound_chk.setChecked(bool(getattr(self._config, "alert_sound_enabled", True)))
        wake_layout.addWidget(self._alert_sound_chk)

        self._voice_alarm_chk = QtWidgets.QCheckBox(
            "Speak Voice Morning Briefing when Alarm rings"
        )
        self._voice_alarm_chk.setChecked(bool(getattr(self._config, "voice_alarm_enabled", True)))
        wake_layout.addWidget(self._voice_alarm_chk)

        self._tts_enabled_chk = QtWidgets.QCheckBox(
            "Speak character replies with Edge-TTS Neural Voice"
        )
        self._tts_enabled_chk.setChecked(bool(getattr(self._config, "tts_enabled", True)))
        wake_layout.addWidget(self._tts_enabled_chk)

        self._tts_auto_narrate_chk = QtWidgets.QCheckBox(
            "Auto-narrate every response immediately (Off by default: narrate on demand via 🔊 button)"
        )
        self._tts_auto_narrate_chk.setChecked(bool(getattr(self._config, "tts_auto_narrate", False)))
        wake_layout.addWidget(self._tts_auto_narrate_chk)

        tts_row = QtWidgets.QHBoxLayout()
        tts_row.setSpacing(8)
        tts_row.addWidget(QtWidgets.QLabel("Character Voice:"))
        self._tts_voice_combo = QtWidgets.QComboBox()
        for v_id, v_lbl in AVAILABLE_VOICE_OPTIONS:
            self._tts_voice_combo.addItem(v_lbl, v_id)
        cur_v = getattr(self._config, "tts_voice", "auto")
        v_idx = self._tts_voice_combo.findData(cur_v)
        if v_idx >= 0:
            self._tts_voice_combo.setCurrentIndex(v_idx)
        tts_row.addWidget(self._tts_voice_combo, 1)

        test_voice_btn = QtWidgets.QPushButton("▶ Test Voice")
        test_voice_btn.setToolTip("Play a voice sample for the selected persona")
        test_voice_btn.clicked.connect(self._test_tts_voice)
        tts_row.addWidget(test_voice_btn)
        wake_layout.addLayout(tts_row)

        mic_row = QtWidgets.QHBoxLayout()
        mic_row.setSpacing(8)
        mic_row.addWidget(QtWidgets.QLabel("Voice Input Language:"))
        self._voice_lang_combo = QtWidgets.QComboBox()
        self._voice_lang_combo.addItem("Auto-detect (English / Tamil)", "auto")
        self._voice_lang_combo.addItem("English", "en")
        self._voice_lang_combo.addItem("Tamil (தமிழ்)", "ta")
        cur_vl = getattr(self._config, "voice_input_language", "auto")
        vl_idx = self._voice_lang_combo.findData(cur_vl)
        if vl_idx >= 0:
            self._voice_lang_combo.setCurrentIndex(vl_idx)
        mic_row.addWidget(self._voice_lang_combo, 1)
        self._voice_auto_send_chk = QtWidgets.QCheckBox("Auto-send after speaking")
        self._voice_auto_send_chk.setChecked(bool(getattr(self._config, "voice_auto_send", False)))
        mic_row.addWidget(self._voice_auto_send_chk)
        wake_layout.addLayout(mic_row)

        alexa_row = QtWidgets.QHBoxLayout()
        alexa_row.setSpacing(8)
        self._alexa_mode_chk = QtWidgets.QCheckBox("Hands-Free Alexa Mode (Wake Word)")
        self._alexa_mode_chk.setChecked(bool(getattr(self._config, "alexa_mode_enabled", False)))
        alexa_row.addWidget(self._alexa_mode_chk)
        alexa_row.addWidget(QtWidgets.QLabel("Wake Word:"))
        self._alexa_wake_edit = QtWidgets.QLineEdit()
        self._alexa_wake_edit.setPlaceholderText("auto (e.g. 'Hey Lumi' / 'Alexa')")
        self._alexa_wake_edit.setText(getattr(self._config, "alexa_wake_word", "auto"))
        alexa_row.addWidget(self._alexa_wake_edit, 1)
        wake_layout.addLayout(alexa_row)

        self._cricket_ticker_chk = QtWidgets.QCheckBox(
            "Show Docked Live Cricket Score Ticker beside character"
        )
        self._cricket_ticker_chk.setChecked(bool(getattr(self._config, "cricket_ticker_enabled", True)))
        wake_layout.addWidget(self._cricket_ticker_chk)

        cricket_team_row = QtWidgets.QHBoxLayout()
        cricket_team_row.setSpacing(8)
        cricket_team_row.addWidget(QtWidgets.QLabel("Preferred Team / Match:"))
        self._cricket_team_edit = QtWidgets.QLineEdit()
        self._cricket_team_edit.setPlaceholderText("e.g. India, Australia, CSK (or blank for auto-track)")
        self._cricket_team_edit.setText(getattr(self._config, "cricket_ticker_team_filter", ""))
        cricket_team_row.addWidget(self._cricket_team_edit, 1)
        wake_layout.addLayout(cricket_team_row)

        # Sound theme selection
        theme_row = QtWidgets.QHBoxLayout()
        theme_row.setSpacing(8)
        theme_row.addWidget(QtWidgets.QLabel("Alarm Ringtone:"))
        self._sound_theme_combo = QtWidgets.QComboBox()
        self._sound_theme_combo.addItem("Digital Beep", "digital_beep")
        self._sound_theme_combo.addItem("Omnitrix Pulse", "omnitrix_pulse")
        self._sound_theme_combo.addItem("Gentle Chimes", "gentle_chime")
        self._sound_theme_combo.addItem("Retro 8-Bit", "retro_8bit")
        curr_theme = getattr(self._config, "alarm_sound_theme", "digital_beep")
        t_idx = self._sound_theme_combo.findData(curr_theme)
        if t_idx >= 0:
            self._sound_theme_combo.setCurrentIndex(t_idx)
        theme_row.addWidget(self._sound_theme_combo, 1)

        test_sound_btn = QtWidgets.QPushButton("▶ Test Ringtone")
        test_sound_btn.setToolTip("Play a sample of the selected sound theme")
        test_sound_btn.clicked.connect(self._test_alarm_sound)
        theme_row.addWidget(test_sound_btn)
        wake_layout.addLayout(theme_row)

        wav_row = QtWidgets.QHBoxLayout()
        wav_row.setSpacing(8)
        wav_row.addWidget(QtWidgets.QLabel("Custom WAV:"))
        self._custom_wav_edit = QtWidgets.QLineEdit(getattr(self._config, "custom_alarm_sound_path", ""))
        self._custom_wav_edit.setPlaceholderText("Optional path to custom .wav file")
        wav_row.addWidget(self._custom_wav_edit, 1)
        browse_wav_btn = QtWidgets.QPushButton("📁 Browse")
        browse_wav_btn.clicked.connect(self._browse_custom_wav)
        wav_row.addWidget(browse_wav_btn)
        wake_layout.addLayout(wav_row)

        row1 = QtWidgets.QHBoxLayout()
        row1.setSpacing(8)
        row1.addWidget(QtWidgets.QLabel("Your Name:"))
        self._wake_user_edit = QtWidgets.QLineEdit(self._config.wake_user_name)
        self._wake_user_edit.setPlaceholderText("Optional (e.g., Alex)")
        row1.addWidget(self._wake_user_edit, 1)

        row1.addWidget(QtWidgets.QLabel("Weather City:"))
        self._wake_city_edit = QtWidgets.QLineEdit(self._config.wake_weather_city)
        self._wake_city_edit.setPlaceholderText("e.g., Chennai")
        row1.addWidget(self._wake_city_edit, 1)
        wake_layout.addLayout(row1)

        row2 = QtWidgets.QHBoxLayout()
        row2.setSpacing(8)
        row2.addWidget(QtWidgets.QLabel("Resume Cooldown:"))
        self._wake_cooldown_spin = QtWidgets.QSpinBox()
        self._wake_cooldown_spin.setRange(1, 1440)
        self._wake_cooldown_spin.setValue(int(self._config.wake_resume_cooldown_minutes))
        self._wake_cooldown_spin.setSuffix(" min")
        row2.addWidget(self._wake_cooldown_spin)
        row2.addStretch(1)

        preview_btn = QtWidgets.QPushButton("Preview Wake-Up Now")
        preview_btn.setToolTip("Show the floating bubble and chat wake greeting right now")
        preview_btn.clicked.connect(self.preview_wake_requested.emit)
        row2.addWidget(preview_btn)
        wake_layout.addLayout(row2)
        vbox.addWidget(wake_box)

        topics_box = QtWidgets.QGroupBox("Customizable Daily Topics (Shown in Greeting && Quick Chips)")
        topics_layout = QtWidgets.QVBoxLayout(topics_box)
        topics_layout.setContentsMargins(8, 6, 8, 6)
        topics_layout.setSpacing(6)

        self._topics_list = QtWidgets.QListWidget()
        self._topics_list.setMinimumHeight(75)
        self._topics_list.itemDoubleClicked.connect(lambda _item: self._edit_topic())
        topics_layout.addWidget(self._topics_list, 1)

        topic_btns = QtWidgets.QHBoxLayout()
        topic_btns.setSpacing(5)
        for caption, handler in (
            ("Add...", self._add_topic),
            ("Edit...", self._edit_topic),
            ("Toggle ON/OFF", self._toggle_topic),
            ("Remove", self._remove_topic),
            ("Up", lambda: self._move_topic(-1)),
            ("Down", lambda: self._move_topic(1)),
            ("Reset Defaults", self._reset_default_topics),
        ):
            btn = QtWidgets.QPushButton(caption)
            btn.clicked.connect(handler)
            topic_btns.addWidget(btn)
        topic_btns.addStretch(1)
        topics_layout.addLayout(topic_btns)
        vbox.addWidget(topics_box, 1)

        self._refresh_topics_list()
        return tab

    def _build_memory_tab(self) -> QtWidgets.QWidget:
        tab = QtWidgets.QWidget()
        vbox = QtWidgets.QVBoxLayout(tab)
        vbox.setContentsMargins(12, 10, 12, 10)
        vbox.setSpacing(10)

        # 1. Chat History & Session Continuity Group
        hist_box, hist_form = self._create_form_card("Persistent Chat History (Session Continuity)", vertical_spacing=6)

        self._persist_history_chk = QtWidgets.QCheckBox("Persist chat conversation history across app restarts")
        self._persist_history_chk.setChecked(bool(getattr(self._config, "persist_chat_history", True)))
        self._add_option_with_hint(
            vbox,
            self._persist_history_chk,
            "Automatically saves messages to disk so conversations resume seamlessly when the app restarts.",
        )
        hist_form.addRow(self._persist_history_chk)

        self._max_history_spin = QtWidgets.QSpinBox()
        self._max_history_spin.setRange(5, 500)
        self._max_history_spin.setSingleStep(5)
        self._max_history_spin.setValue(int(getattr(self._config, "max_saved_history_messages", 50)))
        hist_form.addRow("Max messages to retain in history:", self._max_history_spin)

        clear_hist_btn = QtWidgets.QPushButton("🗑 Clear Saved Chat History Now")
        clear_hist_btn.setStyleSheet(
            "QPushButton{background:#1e293b;color:#f87171;border:1px solid #475569;border-radius:6px;padding:6px 12px;font-weight:600;}"
            "QPushButton:hover{background:#dc2626;color:#ffffff;}"
        )
        clear_hist_btn.clicked.connect(self._clear_saved_chat_history)
        hist_form.addRow("", clear_hist_btn)

        vbox.addWidget(hist_box)

        # 2. Companion Long-Term Memory (Personal Facts & Preferences) Group
        mem_box = QtWidgets.QGroupBox("Long-Term Companion Memory (Personal Facts & Preferences)")
        mem_layout = QtWidgets.QVBoxLayout(mem_box)
        mem_layout.setContentsMargins(10, 8, 10, 8)
        mem_layout.setSpacing(8)

        self._enable_memory_chk = QtWidgets.QCheckBox("Enable Long-Term Companion Memory")
        self._enable_memory_chk.setChecked(bool(getattr(self._config, "enable_long_term_memory", True)))
        self._add_option_with_hint(
            mem_layout,
            self._enable_memory_chk,
            "Your companion remembers personal facts, work preferences, and details you mention in chat or add below.",
        )

        # Quick Add Row
        add_row = QtWidgets.QHBoxLayout()
        add_row.setSpacing(6)
        self._new_memory_edit = QtWidgets.QLineEdit()
        self._new_memory_edit.setPlaceholderText("Type a new fact (e.g. 'I work on Python projects', 'My dog is named Milo')...")
        self._new_memory_edit.setStyleSheet(
            "QLineEdit{background:#1e293b;color:#ffffff;border:1px solid #334155;border-radius:6px;padding:6px 10px;font-size:12px;}"
            "QLineEdit:focus{border-color:#38bdf8;}"
        )
        self._new_memory_edit.returnPressed.connect(self._add_manual_memory)

        add_mem_btn = QtWidgets.QPushButton("+ Add Fact")
        add_mem_btn.setStyleSheet(
            "QPushButton{background:#0284c7;color:#ffffff;border:none;border-radius:6px;padding:6px 14px;font-weight:600;font-size:12px;}"
            "QPushButton:hover{background:#0369a1;}"
        )
        add_mem_btn.clicked.connect(self._add_manual_memory)
        add_row.addWidget(self._new_memory_edit, 1)
        add_row.addWidget(add_mem_btn)
        mem_layout.addLayout(add_row)

        # Scrollable List of Remembered Facts
        self._memories_list_widget = QtWidgets.QListWidget()
        self._memories_list_widget.setStyleSheet(
            "QListWidget{background:#0f172a;border:1px solid #334155;border-radius:8px;padding:4px;color:#f8fafc;font-size:12px;}"
            "QListWidget::item{padding:3px;border-bottom:1px solid #1e293b;}"
        )
        self._memories_draft: List[str] = list(memory_manager.load_memories())
        self._refresh_memories_ui()
        mem_layout.addWidget(self._memories_list_widget, 1)

        # Bottom actions row
        btn_row = QtWidgets.QHBoxLayout()
        self._mem_count_label = QtWidgets.QLabel(f"Total remembered facts: {len(self._memories_draft)}")
        self._mem_count_label.setStyleSheet("color:#94a3b8;font-size:11px;")
        btn_row.addWidget(self._mem_count_label)
        btn_row.addStretch(1)

        clear_all_mems_btn = QtWidgets.QPushButton("Clear All Memories")
        clear_all_mems_btn.setStyleSheet(
            "QPushButton{background:transparent;color:#f87171;border:1px solid #7f1d1d;border-radius:6px;padding:4px 10px;font-size:11px;}"
            "QPushButton:hover{background:#991b1b;color:#ffffff;}"
        )
        clear_all_mems_btn.clicked.connect(self._clear_all_memories_clicked)
        btn_row.addWidget(clear_all_mems_btn)
        mem_layout.addLayout(btn_row)

        vbox.addWidget(mem_box, 1)
        return tab

    def _refresh_memories_ui(self) -> None:
        if not hasattr(self, "_memories_list_widget"):
            return
        self._memories_list_widget.clear()
        if not self._memories_draft:
            item = QtWidgets.QListWidgetItem()
            lbl = QtWidgets.QLabel("No memories stored yet. Type a fact above or tell your companion in chat!")
            lbl.setStyleSheet("color:#64748b;font-style:italic;padding:12px;font-size:12px;")
            lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self._memories_list_widget.addItem(item)
            self._memories_list_widget.setItemWidget(item, lbl)
            item.setSizeHint(lbl.sizeHint())
            if hasattr(self, "_mem_count_label"):
                self._mem_count_label.setText("Total remembered facts: 0")
            return

        for idx, fact in enumerate(self._memories_draft):
            item = QtWidgets.QListWidgetItem()
            row_widget = QtWidgets.QWidget()
            row_layout = QtWidgets.QHBoxLayout(row_widget)
            row_layout.setContentsMargins(6, 4, 6, 4)
            row_layout.setSpacing(8)

            num_lbl = QtWidgets.QLabel(f"{idx+1}.")
            num_lbl.setStyleSheet("color:#38bdf8;font-weight:bold;font-size:11px;")
            row_layout.addWidget(num_lbl)

            fact_lbl = QtWidgets.QLabel(fact)
            fact_lbl.setWordWrap(True)
            fact_lbl.setStyleSheet("color:#f1f5f9;font-size:12px;")
            row_layout.addWidget(fact_lbl, 1)

            del_btn = QtWidgets.QPushButton("✕")
            del_btn.setFixedSize(24, 24)
            del_btn.setToolTip("Delete this memory")
            del_btn.setStyleSheet(
                "QPushButton{background:#1e293b;color:#94a3b8;border:1px solid #334155;border-radius:12px;font-weight:bold;font-size:11px;}"
                "QPushButton:hover{background:#ef4444;color:#ffffff;border-color:#ef4444;}"
            )
            del_btn.clicked.connect(lambda _, f=fact: self._delete_single_memory(f))
            row_layout.addWidget(del_btn)

            row_widget.setLayout(row_layout)
            self._memories_list_widget.addItem(item)
            item.setSizeHint(row_widget.sizeHint())
            self._memories_list_widget.setItemWidget(item, row_widget)

        if hasattr(self, "_mem_count_label"):
            self._mem_count_label.setText(f"Total remembered facts: {len(self._memories_draft)}")

    def _add_manual_memory(self) -> None:
        text = self._new_memory_edit.text().strip()
        if not text:
            return
        if text.lower() in [m.lower() for m in self._memories_draft]:
            QtWidgets.QMessageBox.information(self, "Already Remembered", f"'{text}' is already in companion memory.")
            return
        self._memories_draft.append(text)
        memory_manager.save_memories(self._memories_draft)
        self._new_memory_edit.clear()
        self._refresh_memories_ui()

    def _delete_single_memory(self, fact: str) -> None:
        self._memories_draft = [m for m in self._memories_draft if m != fact]
        memory_manager.save_memories(self._memories_draft)
        self._refresh_memories_ui()

    def _clear_all_memories_clicked(self) -> None:
        if not self._memories_draft:
            return
        ret = QtWidgets.QMessageBox.question(
            self,
            "Clear All Memories?",
            "Are you sure you want to delete all long-term memories and facts? This cannot be undone.",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
        )
        if ret == QtWidgets.QMessageBox.StandardButton.Yes:
            self._memories_draft.clear()
            memory_manager.save_memories(self._memories_draft)
            self._refresh_memories_ui()

    def _clear_saved_chat_history(self) -> None:
        ret = QtWidgets.QMessageBox.question(
            self,
            "Clear Saved Chat History?",
            "Are you sure you want to clear saved chat conversation history on disk?",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
        )
        if ret == QtWidgets.QMessageBox.StandardButton.Yes:
            hist_file = _resolve_history_file()
            try:
                hist_file.write_text("[]", encoding="utf-8")
            except Exception:
                pass
            QtWidgets.QMessageBox.information(self, "History Cleared", "Saved conversation history has been cleared.")

    def _refresh_topics_list(self, select_row: Optional[int] = None) -> None:
        self._topics_list.clear()
        for t in self._topics_draft:
            tag = "ON" if t.get("enabled", True) else "OFF"
            kind = str(t.get("kind") or "custom_prompt")
            detail = str(t.get("query") or t.get("prompt") or "").strip()
            suffix = f" — {detail[:48]}" if detail else ""
            item = QtWidgets.QListWidgetItem(f"[{tag}] {t['label']} ({kind}){suffix}")
            item.setData(QtCore.Qt.ItemDataRole.UserRole, t["id"])
            self._topics_list.addItem(item)
        if select_row is not None and 0 <= select_row < self._topics_list.count():
            self._topics_list.setCurrentRow(select_row)

    def _add_topic(self) -> None:
        dlg = TopicEditorDialog(parent=self)
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            topic = dlg.build_topic()
            self._topics_draft.append(topic)
            self._topics_draft = _resolved_topics(self._topics_draft)
            self._refresh_topics_list(select_row=len(self._topics_draft) - 1)

    def _edit_topic(self) -> None:
        row = self._topics_list.currentRow()
        if row < 0 or row >= len(self._topics_draft):
            return
        dlg = TopicEditorDialog(topic=self._topics_draft[row], parent=self)
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self._topics_draft[row] = dlg.build_topic()
            self._topics_draft = _resolved_topics(self._topics_draft)
            self._refresh_topics_list(select_row=min(row, len(self._topics_draft) - 1))

    def _toggle_topic(self) -> None:
        row = self._topics_list.currentRow()
        if row < 0 or row >= len(self._topics_draft):
            return
        self._topics_draft[row]["enabled"] = not bool(self._topics_draft[row].get("enabled", True))
        self._refresh_topics_list(select_row=row)

    def _remove_topic(self) -> None:
        row = self._topics_list.currentRow()
        if row < 0 or row >= len(self._topics_draft):
            return
        self._topics_draft.pop(row)
        self._refresh_topics_list(select_row=min(row, len(self._topics_draft) - 1))

    def _move_topic(self, delta: int) -> None:
        row = self._topics_list.currentRow()
        target = row + delta
        if row < 0 or target < 0 or target >= len(self._topics_draft):
            return
        self._topics_draft[row], self._topics_draft[target] = (
            self._topics_draft[target],
            self._topics_draft[row],
        )
        self._refresh_topics_list(select_row=target)

    def _reset_default_topics(self) -> None:
        self._topics_draft = default_custom_topics()
        self._refresh_topics_list(select_row=0 if self._topics_draft else None)

    def _refresh_custom_apis_list(self) -> None:
        self._custom_apis_list.clear()
        for ep in api_tools.load_custom_apis():
            tag = "ON" if ep.enabled else "OFF"
            text = f"[{tag}] {ep.name} ({ep.category}) — {ep.method} {ep.base_url}{ep.default_path}"
            item = QtWidgets.QListWidgetItem(text)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, ep.id)
            self._custom_apis_list.addItem(item)

    def _refresh_builtin_status(self) -> None:
        checks = [
            ("OpenWeather", bool(os.getenv("OPENWEATHER_API_KEY"))),
            ("NewsAPI", bool(os.getenv("NEWSAPI_KEY"))),
            ("Google Maps", bool(os.getenv("GOOGLE_MAPS_API_KEY"))),
            ("Database", bool(os.getenv("SQLITE_DB_PATH") or os.getenv("DATABASE_API_URL"))),
            ("Email", bool(os.getenv("EMAIL_USER") and os.getenv("EMAIL_PASSWORD"))),
            ("Calendar", bool(os.getenv("GOOGLE_CALENDAR_TOKEN") or os.getenv("CALENDAR_ICS_URL") or os.getenv("CALENDAR_ICS_PATH"))),
            ("Payments", bool(os.getenv("STRIPE_API_KEY") or (os.getenv("RAZORPAY_KEY_ID") and os.getenv("RAZORPAY_KEY_SECRET")))),
        ]
        summary = " · ".join(f"{name}: {'Configured' if ok else 'Not set'}" for name, ok in checks)
        self._builtin_status_lbl.setText(f"Optional/Pro Keys: {summary}")

    def _selected_custom_api(self) -> Optional[api_tools.CustomApiEndpoint]:
        item = self._custom_apis_list.currentItem()
        if item is None:
            return None
        api_id = str(item.data(QtCore.Qt.ItemDataRole.UserRole) or "")
        for ep in api_tools.load_custom_apis():
            if ep.id == api_id:
                return ep
        return None

    def _add_custom_api(self) -> None:
        dlg = CustomApiEditorDialog(parent=self)
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            api_tools.upsert_custom_api(dlg.build_endpoint())
            dlg.save_secret_if_entered()
            self._refresh_custom_apis_list()

    def _edit_custom_api(self) -> None:
        ep = self._selected_custom_api()
        if ep is None:
            return
        dlg = CustomApiEditorDialog(endpoint=ep, parent=self)
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            api_tools.upsert_custom_api(dlg.build_endpoint())
            dlg.save_secret_if_entered()
            self._refresh_custom_apis_list()

    def _delete_custom_api(self) -> None:
        ep = self._selected_custom_api()
        if ep is None:
            return
        api_tools.delete_custom_api(ep.id)
        self._refresh_custom_apis_list()

    def _test_custom_api(self) -> None:
        ep = self._selected_custom_api()
        if ep is None:
            return

        def _confirm_test(title: str, detail: str, _risk: str) -> bool:
            res = QtWidgets.QMessageBox.question(
                self,
                title,
                detail,
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            )
            return res == QtWidgets.QMessageBox.StandardButton.Yes

        policy = api_tools.ApiToolsPolicy(confirm_callback=_confirm_test)
        out = api_tools.call_custom_api(ep.id, policy=policy)
        QtWidgets.QMessageBox.information(self, f"Test Result: {ep.name}", out[:1200])

    def _open_builtin_credentials(self) -> None:
        dlg = BuiltInApisDialog(parent=self)
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            dlg.save_to_env()
            self._refresh_builtin_status()

    def _on_preset_selected(self, label: str) -> None:
        if label in PERSONA_PRESETS:
            self._persona_edit.setPlainText(PERSONA_PRESETS[label])

    def _on_theme_changed(self) -> None:
        tid = self._theme_combo.currentData() if hasattr(self, "_theme_combo") else "auto"
        self._theme = get_ui_theme(tid, character_id=self._selected_character_id)
        self.setStyleSheet(get_dialog_qss(self._theme))

    def _refresh_provider_hint(self, provider: str) -> None:
        if provider == "ollama":
            installed = chatbot.list_ollama_models(timeout=0.35)
            if installed:
                self._provider_hint_lbl.setText(
                    f"100% free unlimited local AI · Installed: {', '.join(installed[:4])}"
                )
            else:
                self._provider_hint_lbl.setText(
                    "100% free local AI via Ollama (127.0.0.1:11434) — no API key needed."
                )
        elif provider == "gemini":
            self._provider_hint_lbl.setText(
                "Free tier tips: 'gemini-3.5-flash-lite' or 'gemma-4-31b-it' have higher daily limits than 3.8-flash."
            )
        elif provider == "openai":
            self._provider_hint_lbl.setText(
                "OpenAI (api.openai.com, sk-... key at platform.openai.com) · Models: gpt-4.1-mini, gpt-4.1, gpt-5-mini, gpt-4o, o4-mini"
            )
        elif provider == "deepseek":
            self._provider_hint_lbl.setText(
                "DeepSeek (api.deepseek.com, sk-... key at platform.deepseek.com) · Models: deepseek-chat (V3), deepseek-reasoner (R1)"
            )
        elif provider == "groq":
            self._provider_hint_lbl.setText(
                "Free cloud tier (no credit card, gsk_... key) at console.groq.com · Models: openai/gpt-oss-120b, openai/gpt-oss-20b, qwen/qwen3.8-27b"
            )
        elif provider == "grok":
            self._provider_hint_lbl.setText(
                "xAI Grok via api.x.ai/v1 (xai-... key, console.x.ai) · Models: grok-4-1-fast, grok-4.7, grok-3"
            )
        elif provider == "nvidia":
            self._provider_hint_lbl.setText(
                "Free developer API tier at build.nvidia.com · Default: meta/muse-glimmer-30b"
            )
        else:
            self._provider_hint_lbl.setText("Offline demo mode (no API key or internet required).")

    def _populate_models(
        self,
        provider: str,
        selected_model: Optional[str] = None,
        query_live: bool = False,
        preloaded_models: Optional[List[str]] = None,
    ) -> None:
        models: List[str] = list(preloaded_models) if preloaded_models else []
        if not models and (query_live or provider == "ollama"):
            models = chatbot.list_provider_models(provider, timeout=0.6 if not query_live else 2.5)
        if not models:
            models = list(chatbot.PROVIDER_SPECS.get(provider, {}).get("models", []))
        chosen = chatbot.normalize_model_for_provider(provider, selected_model)
        if not selected_model and models and chosen not in models:
            chosen = models[0]

        self._model_combo.blockSignals(True)
        self._model_combo.clear()
        for m in models:
            self._model_combo.addItem(m)
        if chosen and chosen not in models:
            self._model_combo.addItem(chosen)
        self._model_combo.setCurrentText(chosen)
        self._model_combo.blockSignals(False)

    def _on_refresh_models(self) -> None:
        provider = self._provider_combo.currentText()
        live = chatbot.list_provider_models(provider, timeout=2.5)
        if live:
            self._populate_models(provider, selected_model=live[0], preloaded_models=live)
            self._provider_hint_lbl.setText(f"Loaded {len(live)} live {provider} model(s): {', '.join(live[:4])}")
        else:
            self._refresh_provider_hint(provider)

    def _on_provider_changed(self, provider: str) -> None:
        self._populate_models(provider, selected_model=None, query_live=False)
        self._refresh_provider_hint(provider)

    def _open_avatar_gallery(self) -> None:
        cur_theme = self._theme_combo.currentData() if hasattr(self, "_theme_combo") else getattr(self._config, "ui_theme", "auto")
        dlg = AvatarGalleryDialog(self, current_character_id=self._selected_character_id, ui_theme=cur_theme)
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            preset, sync_persona = dlg.get_selected_preset()
            self._selected_character_id = preset.id
            self._name_edit.setText(preset.name)
            self._sprite_edit.setText("")
            if sync_persona and preset.personality_prompt:
                self._persona_edit.setPlainText(preset.personality_prompt)
            if hasattr(self, "_theme_combo"):
                self._theme_combo.setCurrentIndex(0)
            self._update_char_preset_label()

    def _update_char_preset_label(self) -> None:
        preset = get_character_preset(self._selected_character_id)
        sprite_val = self._sprite_edit.text().strip() if hasattr(self, "_sprite_edit") else ""
        if sprite_val:
            self._current_char_lbl.setText(f"Custom Sprite ({Path(sprite_val).name})")
        else:
            self._current_char_lbl.setText(
                f"<b><font color='{preset.accent_color}'>{preset.name}</font></b> ({preset.category})"
            )
        if hasattr(self, "_theme_combo") and self._theme_combo.count() > 0:
            self._theme_combo.setItemText(0, f"✨ Auto (Match Avatar: {preset.name})")
            if self._theme_combo.currentData() == "auto":
                self._on_theme_changed()

    def _browse_sprite(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Choose Character Image or Animated GIF",
            "",
            "Images (*.png *.gif *.webp *.jpg *.jpeg *.bmp)",
        )
        if path:
            self._sprite_edit.setText(path)

    def _browse_allowed_folder(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Select Allowed Folder")
        if folder:
            existing = [
                ln.strip()
                for ln in self._allowed_dirs_edit.toPlainText().splitlines()
                if ln.strip()
            ]
            if folder not in existing:
                existing.append(folder)
            self._allowed_dirs_edit.setPlainText("\n".join(existing))

    def _add_all_drives(self) -> None:
        existing = [
            ln.strip()
            for ln in self._allowed_dirs_edit.toPlainText().splitlines()
            if ln.strip()
        ]
        seen = {p.lower() for p in existing}
        for info in system_tools.get_available_drives():
            if info.get("ready", True) and info.get("root"):
                root_str = str(info["root"])
                if root_str.lower() not in seen:
                    seen.add(root_str.lower())
                    existing.append(root_str)
        self._allowed_dirs_edit.setPlainText("\n".join(existing))

    def updated_config(self) -> CharacterConfig:
        self._config.character_name = self._name_edit.text().strip() or "Lumi"
        self._config.character_id = self._selected_character_id
        self._config.personality_prompt = (
            self._persona_edit.toPlainText().strip() or PERSONA_PRESETS["Cute Desktop Pet"]
        )
        self._config.sprite_path = self._sprite_edit.text().strip()
        self._config.character_size = int(self._size_spin.value())
        self._config.provider = self._provider_combo.currentText()
        self._config.model_name = chatbot.normalize_model_for_provider(
            self._config.provider,
            self._model_combo.currentText().strip(),
        )
        self._config.thinking_level = self._thinking_combo.currentText()
        self._config.use_tools = self._tools_chk.isChecked()
        self._config.enable_system_tools = self._sys_tools_chk.isChecked()
        self._config.confirm_app_launch = self._confirm_launch_chk.isChecked()
        self._config.allow_all_user_folders = self._all_folders_chk.isChecked()
        self._config.allowed_folders = [
            ln.strip()
            for ln in self._allowed_dirs_edit.toPlainText().splitlines()
            if ln.strip()
        ] or system_tools.default_allowed_dir_strings()
        self._config.wake_greeting_enabled = self._wake_enabled_chk.isChecked()
        self._config.wake_open_chat = self._wake_open_chat_chk.isChecked()
        self._config.wake_on_system_resume = self._wake_resume_chk.isChecked()
        self._config.wake_auto_fetch_briefing = self._wake_briefing_chk.isChecked()
        self._config.wake_user_name = self._wake_user_edit.text().strip()
        self._config.wake_weather_city = self._wake_city_edit.text().strip() or "Chennai"
        self._config.wake_resume_cooldown_minutes = int(self._wake_cooldown_spin.value())
        self._config.custom_topics = _resolved_topics(copy.deepcopy(self._topics_draft))
        self._config.alert_sound_enabled = self._alert_sound_chk.isChecked()
        self._config.alarm_sound_theme = self._sound_theme_combo.currentData() or "digital_beep"
        self._config.custom_alarm_sound_path = self._custom_wav_edit.text().strip()
        self._config.voice_alarm_enabled = self._voice_alarm_chk.isChecked()
        if hasattr(self, "_tts_enabled_chk"):
            self._config.tts_enabled = self._tts_enabled_chk.isChecked()
        if hasattr(self, "_tts_auto_narrate_chk"):
            self._config.tts_auto_narrate = self._tts_auto_narrate_chk.isChecked()
        if hasattr(self, "_tts_voice_combo"):
            self._config.tts_voice = self._tts_voice_combo.currentData() or "auto"
        if hasattr(self, "_voice_lang_combo"):
            self._config.voice_input_language = self._voice_lang_combo.currentData() or "auto"
        if hasattr(self, "_voice_auto_send_chk"):
            self._config.voice_auto_send = self._voice_auto_send_chk.isChecked()
        if hasattr(self, "_alexa_mode_chk"):
            self._config.alexa_mode_enabled = self._alexa_mode_chk.isChecked()
        if hasattr(self, "_alexa_wake_edit"):
            self._config.alexa_wake_word = self._alexa_wake_edit.text().strip() or "auto"
        if hasattr(self, "_cricket_ticker_chk"):
            self._config.cricket_ticker_enabled = self._cricket_ticker_chk.isChecked()
        if hasattr(self, "_cricket_team_edit"):
            self._config.cricket_ticker_team_filter = self._cricket_team_edit.text().strip()
        if hasattr(self, "_theme_combo"):
            self._config.ui_theme = self._theme_combo.currentData() or "auto"
        if hasattr(self, "_persist_history_chk"):
            self._config.persist_chat_history = self._persist_history_chk.isChecked()
        if hasattr(self, "_max_history_spin"):
            self._config.max_saved_history_messages = int(self._max_history_spin.value())
        if hasattr(self, "_enable_memory_chk"):
            self._config.enable_long_term_memory = self._enable_memory_chk.isChecked()
        if hasattr(self, "_memories_draft"):
            self._config.companion_memories = list(self._memories_draft)
        return self._config

    def _browse_custom_wav(self) -> None:
        p, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Choose Custom Alarm Sound", "", "WAV Audio Files (*.wav)"
        )
        if p:
            self._custom_wav_edit.setText(p)

    def _test_alarm_sound(self) -> None:
        theme = self._sound_theme_combo.currentData() or "digital_beep"
        custom_p = self._custom_wav_edit.text().strip()
        stop_ev = threading.Event()
        threading.Timer(2.0, stop_ev.set).start()
        threading.Thread(
            target=lambda: play_alarm_ringtone(theme, custom_p, stop_ev), daemon=True
        ).start()

    def _test_tts_voice(self) -> None:
        sel_voice = self._tts_voice_combo.currentData() or "auto"
        cid = self._selected_character_id or "lumi"
        preset = get_character_preset(cid)
        sample = f"Hello! I am {preset.name}. My neural voice is ready to chat with you!"
        mgr = TextToSpeechManager()
        mgr.speak(sample, character_id=cid, voice_override=sel_voice)

    def apply_system_changes(self, env_path: Optional[Path] = None, startup_dir: Optional[Path] = None) -> bool:
        """Persist any newly entered API keys to .env and update Windows Startup if toggled."""
        keys_changed = False
        for field_edit, env_name in (
            (self._gemini_key_edit, "GEMINI_API_KEY"),
            (self._openai_key_edit, "OPENAI_API_KEY"),
            (self._deepseek_key_edit, "DEEPSEEK_API_KEY"),
            (self._groq_key_edit, "GROQ_API_KEY"),
            (self._grok_key_edit, "GROK_API_KEY"),
            (self._nvidia_key_edit, "NVIDIA_API_KEY"),
            (self._tavily_key_edit, "TAVILY_API_KEY"),
        ):
            val = field_edit.text().strip()
            if val:
                chatbot.save_env_key(env_name, val, env_path=env_path)
                keys_changed = True

        desired_startup = self._startup_chk.isChecked()
        if desired_startup != self._initial_startup or (desired_startup and startup_dir is None):
            set_startup_enabled(desired_startup, startup_dir=startup_dir)
        return keys_changed


# ============================================================
# ALARM & REMINDER ALERT POPUP
# ============================================================

class AlertNotificationPopup(QtWidgets.QWidget):
    """Floating frosted-glass alert card for alarms & reminders."""

    def __init__(
        self,
        title: str,
        message: str,
        target_id: str,
        is_alarm: bool = False,
        accent_color: str = "#38bdf8",
        sound_enabled: bool = True,
        sound_theme: str = "digital_beep",
        custom_sound_path: str = "",
        on_done: Optional[Any] = None,
        on_snooze: Optional[Any] = None,
        parent: Optional[QtWidgets.QWidget] = None,
    ):
        super().__init__(
            parent,
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
            | QtCore.Qt.WindowType.Tool,
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._on_done = on_done
        self._on_snooze = on_snooze
        self._target_id = target_id
        self._is_alarm = is_alarm
        self._sound_enabled = sound_enabled
        self._sound_theme = sound_theme
        self._custom_sound_path = custom_sound_path
        self._stop_sound_event = threading.Event()
        self._sound_thread: Optional[threading.Thread] = None

        if is_alarm and sound_enabled and sys.platform == "win32":
            self._start_continuous_alarm()
        elif not is_alarm and sound_enabled and sys.platform == "win32":
            play_alert_sound("reminder", enabled=True)

        vbox = QtWidgets.QVBoxLayout(self)
        vbox.setContentsMargins(8, 8, 8, 8)

        card = QtWidgets.QFrame()
        card.setObjectName("alertCard")
        border_col = "#ef4444" if is_alarm else accent_color
        card.setStyleSheet(
            f"QFrame#alertCard {{"
            f"  background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(30, 41, 59, 0.98), stop:1 rgba(15, 23, 42, 0.98));"
            f"  border: 2px solid {border_col};"
            f"  border-radius: 14px;"
            f"}}"
        )
        card_layout = QtWidgets.QVBoxLayout(card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        card_layout.setSpacing(8)

        # Header
        hdr = QtWidgets.QHBoxLayout()
        hdr_icon = QtWidgets.QLabel("🚨" if is_alarm else "⏰")
        hdr_icon.setStyleSheet("font-size: 18px;")
        hdr.addWidget(hdr_icon)

        hdr_title = QtWidgets.QLabel(title)
        hdr_title.setStyleSheet(f"font-size: 14px; font-weight: bold; color: {border_col};")
        hdr.addWidget(hdr_title)
        hdr.addStretch(1)

        close_btn = QtWidgets.QPushButton("✕")
        close_btn.setFixedSize(22, 22)
        close_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #94a3b8; border: none; font-size: 13px; font-weight: bold; } "
            "QPushButton:hover { color: #f8fafc; }"
        )
        close_btn.clicked.connect(self.close)
        hdr.addWidget(close_btn)
        card_layout.addLayout(hdr)

        # Message
        msg_lbl = QtWidgets.QLabel(message)
        msg_lbl.setWordWrap(True)
        msg_lbl.setStyleSheet("font-size: 13px; color: #f8fafc; line-height: 1.4;")
        card_layout.addWidget(msg_lbl)

        # Buttons
        btn_row = QtWidgets.QHBoxLayout()
        btn_row.setSpacing(8)

        done_btn = QtWidgets.QPushButton("✓ Stop Alarm" if is_alarm else "✓ Done")
        hover_col = "#b91c1c" if is_alarm else "#2563eb"
        done_btn.setStyleSheet(
            f"QPushButton {{"
            f"  background: {border_col}; color: #ffffff; border: none; "
            f"  border-radius: 8px; padding: 6px 14px; font-weight: bold; font-size: 12px;"
            f"}}"
            f"QPushButton:hover {{ background: {hover_col}; }}"
        )
        done_btn.clicked.connect(self._handle_done)
        btn_row.addWidget(done_btn)

        snooze_btn = QtWidgets.QPushButton("⏳ Snooze 5m")
        snooze_btn.setStyleSheet(
            "QPushButton {"
            "  background: #1e293b; color: #38bdf8; border: 1px solid #334155; "
            "  border-radius: 8px; padding: 6px 12px; font-size: 12px; font-weight: bold;"
            "}"
            "QPushButton:hover { background: #334155; border-color: #38bdf8; }"
        )
        snooze_btn.clicked.connect(lambda: self._handle_snooze(5))
        btn_row.addWidget(snooze_btn)

        btn_row.addStretch(1)
        card_layout.addLayout(btn_row)

        vbox.addWidget(card)
        self.resize(340, 150)
        self.setMinimumWidth(320)

        # Auto-close after 60 seconds
        self._auto_timer = QtCore.QTimer(self)
        self._auto_timer.setSingleShot(True)
        self._auto_timer.setInterval(60000)
        self._auto_timer.timeout.connect(self.close)
        self._auto_timer.start()

    def _start_continuous_alarm(self) -> None:
        def _loop():
            play_alarm_ringtone(
                theme=self._sound_theme,
                custom_wav_path=self._custom_sound_path,
                stop_event=self._stop_sound_event,
            )

        self._sound_thread = threading.Thread(target=_loop, daemon=True)
        self._sound_thread.start()

    def stop_sound(self) -> None:
        if hasattr(self, "_stop_sound_event"):
            self._stop_sound_event.set()
        stop_voice_briefing()

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        self.stop_sound()
        super().closeEvent(event)

    def _handle_done(self) -> None:
        self.stop_sound()
        if self._on_done:
            self._on_done()
        self.close()

    def _handle_snooze(self, mins: int) -> None:
        self.stop_sound()
        if self._on_snooze:
            self._on_snooze(mins)
        self.close()


# ============================================================
# TASKS, ALARMS & REMINDERS DIALOG
# ============================================================

class TasksDialog(QtWidgets.QDialog):
    """Full-featured interactive management dialog for To-Dos, Alarms & Reminders."""

    def __init__(
        self,
        parent: Optional[QtWidgets.QWidget] = None,
        config: Optional[CharacterConfig] = None,
        on_data_changed: Optional[Any] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Tasks, Alarms & Reminders")
        self.resize(680, 660)
        self.setMinimumSize(580, 540)
        self._config = config
        self._theme = get_ui_theme(getattr(config, "ui_theme", "auto"), character_id=getattr(config, "character_id", "lumi"))
        self.setStyleSheet(get_tasks_dialog_qss(self._theme))
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAutoFillBackground(True)
        apply_dialog_dark_palette(self, base_bg=self._theme.dialog_pane_bg, window_bg=self._theme.dialog_bg)

        self._on_data_changed = on_data_changed
        self._todo_filter = "pending"
        self._syncing_time = False

        vbox = QtWidgets.QVBoxLayout(self)
        vbox.setContentsMargins(18, 16, 18, 16)
        vbox.setSpacing(12)

        # Header
        hdr = QtWidgets.QHBoxLayout()
        title_box = QtWidgets.QVBoxLayout()
        self._title_lbl = QtWidgets.QLabel("📋 Tasks & Schedule")
        self._title_lbl.setStyleSheet(f"font-size: 17px; font-weight: bold; color: {self._theme.accent_color};")
        sub = QtWidgets.QLabel("Your persistent personal organizer & alarm engine")
        sub.setStyleSheet("font-size: 12px; color: #94a3b8;")
        title_box.addWidget(self._title_lbl)
        title_box.addWidget(sub)
        hdr.addLayout(title_box)
        hdr.addStretch(1)
        vbox.addLayout(hdr)

        # Tabs
        self._tabs = QtWidgets.QTabWidget()
        vbox.addWidget(self._tabs, 1)

        self._build_todo_tab()
        self._build_alarms_tab()
        self._build_reminders_tab()
        self._build_pomodoro_tab()

        self._pomo_ui_timer = QtCore.QTimer(self)
        self._pomo_ui_timer.setInterval(1000)
        self._pomo_ui_timer.timeout.connect(self.refresh_pomodoro)
        self._pomo_ui_timer.start()

        # Footer
        footer = QtWidgets.QHBoxLayout()
        self._footer_lbl = QtWidgets.QLabel("Changes are saved automatically.")
        self._footer_lbl.setStyleSheet("font-size: 12px; color: #94a3b8;")
        footer.addWidget(self._footer_lbl)
        footer.addStretch(1)
        close_btn = QtWidgets.QPushButton("Close")
        close_btn.setFixedHeight(32)
        close_btn.setMinimumWidth(80)
        close_btn.setStyleSheet(
            "QPushButton { background: #334155; color: #ffffff; font-weight: bold; border-radius: 6px; } "
            "QPushButton:hover { background: #475569; }"
        )
        close_btn.clicked.connect(self.close)
        footer.addWidget(close_btn)
        vbox.addLayout(footer)

        self.refresh_data()

    def _set_footer_status(self, text: str, status_type: str = "info") -> None:
        """Update dialog footer label with clear color coding."""
        if not hasattr(self, "_footer_lbl"):
            return
        colors = {
            "success": "#4ade80",
            "warning": "#facc15",
            "error": "#f87171",
            "info": "#94a3b8",
        }
        col = colors.get(status_type, "#94a3b8")
        weight = "bold" if status_type in ("success", "warning", "error") else "500"
        self._footer_lbl.setText(text)
        self._footer_lbl.setStyleSheet(f"font-size: 12px; color: {col}; font-weight: {weight};")

    def _build_todo_tab(self) -> None:
        tab = QtWidgets.QFrame(self)
        tab.setObjectName("todoTab")
        tab.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        tab.setAutoFillBackground(True)
        apply_dialog_dark_palette(tab, base_bg=self._theme.dialog_pane_bg, window_bg=self._theme.dialog_pane_bg)
        tab.setStyleSheet(f"QFrame#todoTab {{ background: {self._theme.dialog_pane_bg}; border: none; }}")
        layout = QtWidgets.QVBoxLayout(tab)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        # Filter bar
        f_row = QtWidgets.QHBoxLayout()
        f_lbl = QtWidgets.QLabel("View:")
        f_lbl.setStyleSheet("font-weight: bold; color: #94a3b8; font-size: 12px;")
        f_row.addWidget(f_lbl)

        self._f_pending_btn = QtWidgets.QPushButton("Pending")
        self._f_pending_btn.setCheckable(True)
        self._f_pending_btn.setChecked(True)
        self._f_pending_btn.setFixedHeight(32)
        self._f_pending_btn.clicked.connect(lambda: self._set_todo_filter("pending"))
        f_row.addWidget(self._f_pending_btn)

        self._f_completed_btn = QtWidgets.QPushButton("Completed")
        self._f_completed_btn.setCheckable(True)
        self._f_completed_btn.setFixedHeight(32)
        self._f_completed_btn.clicked.connect(lambda: self._set_todo_filter("completed"))
        f_row.addWidget(self._f_completed_btn)

        self._f_all_btn = QtWidgets.QPushButton("All")
        self._f_all_btn.setCheckable(True)
        self._f_all_btn.setFixedHeight(32)
        self._f_all_btn.clicked.connect(lambda: self._set_todo_filter("all"))
        f_row.addWidget(self._f_all_btn)

        f_row.addStretch(1)

        self._clear_done_btn = QtWidgets.QPushButton("🧹 Clear Completed")
        self._clear_done_btn.setFixedHeight(32)
        self._clear_done_btn.setMinimumWidth(140)
        self._clear_done_btn.setSizePolicy(QtWidgets.QSizePolicy.Policy.Minimum, QtWidgets.QSizePolicy.Policy.Fixed)
        self._clear_done_btn.setStyleSheet(
            "QPushButton{background:#334155;color:#e2e8f0;border-radius:6px;padding:4px 10px;font-size:11px;}"
            "QPushButton:hover{background:#475569;color:#fff;}"
        )
        self._clear_done_btn.clicked.connect(self._clear_completed_todos)
        f_row.addWidget(self._clear_done_btn)
        layout.addLayout(f_row)

        # Priority explanation guide
        pri_guide = QtWidgets.QLabel("Priority Guide: 🔴 High (Urgent / Must do today) • 🟡 Medium (Standard) • 🟢 Low (Flexible / Casual)")
        pri_guide.setStyleSheet("font-size: 11px; color: #94a3b8; padding: 2px 4px;")
        layout.addWidget(pri_guide)

        # Scroll area for items
        self._todo_scroll = QtWidgets.QScrollArea()
        self._todo_scroll.setWidgetResizable(True)
        self._todo_scroll.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        self._todo_scroll.viewport().setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        self._todo_scroll.setStyleSheet(f"background: {self._theme.dialog_pane_bg}; border: none;")
        self._todo_scroll.viewport().setStyleSheet(f"background: {self._theme.dialog_pane_bg}; border: none;")
        self._todo_container = QtWidgets.QFrame(self)
        self._todo_container.setObjectName("todoContainer")
        self._todo_container.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        self._todo_container.setAutoFillBackground(True)
        apply_dialog_dark_palette(self._todo_container, base_bg=self._theme.dialog_pane_bg, window_bg=self._theme.dialog_pane_bg)
        self._todo_container.setStyleSheet(f"QFrame#todoContainer {{ background: {self._theme.dialog_pane_bg}; border: none; }}")
        self._todo_layout = QtWidgets.QVBoxLayout(self._todo_container)
        self._todo_layout.setContentsMargins(4, 4, 12, 4)
        self._todo_layout.setSpacing(8)
        self._todo_layout.addStretch(1)
        self._todo_scroll.setWidget(self._todo_container)
        layout.addWidget(self._todo_scroll, 1)

        # Add task input row
        add_box = QtWidgets.QFrame()
        add_box.setObjectName("todoAddBox")
        add_box.setStyleSheet("QFrame#todoAddBox { background: #111827; border: 1.5px solid #1e293b; border-radius: 8px; }")
        add_layout = QtWidgets.QHBoxLayout(add_box)
        add_layout.setContentsMargins(8, 8, 8, 8)
        add_layout.setSpacing(8)

        self._new_todo_input = QtWidgets.QLineEdit()
        self._new_todo_input.setFixedHeight(36)
        self._new_todo_input.setPlaceholderText("+ Add a new task (e.g. Finish client presentation)...")
        apply_dialog_dark_palette(self._new_todo_input, base_bg="#1e293b")
        self._new_todo_input.setStyleSheet(
            f"QLineEdit {{ background-color: #1e293b; color: #ffffff; border: 1.5px solid #334155; border-radius: 6px; padding: 6px 10px; font-size: 13px; selection-background-color: #2563eb; selection-color: #ffffff; }} "
            f"QLineEdit:focus {{ border-color: {self._theme.accent_color}; color: #ffffff; background-color: #1e293b; }}"
        )
        self._new_todo_input.returnPressed.connect(self._on_add_todo)
        add_layout.addWidget(self._new_todo_input, 1)

        combo_style = (
            f"QComboBox {{ background-color: #1e293b; color: #ffffff; border: 1.5px solid #334155; border-radius: 6px; padding: 5px 10px; font-size: 12px; }} "
            f"QComboBox:hover {{ border-color: {self._theme.accent_color}; }} "
            f"QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: top right; width: 22px; border-left: 1px solid #334155; border-top-right-radius: 6px; border-bottom-right-radius: 6px; background-color: #1e293b; }} "
            f"QComboBox QAbstractItemView {{ background-color: #1e293b; color: #ffffff; selection-background-color: {self._theme.accent_hover}; selection-color: #ffffff; border: 1px solid #475569; border-radius: 6px; padding: 4px; outline: none; }} "
            f"QComboBox QAbstractItemView::item {{ color: #ffffff; padding: 6px 12px; min-height: 24px; border-radius: 4px; }} "
            f"QComboBox QAbstractItemView::item:hover {{ background-color: #334155; color: {self._theme.accent_color}; }} "
            f"QComboBox QAbstractItemView::item:selected {{ background-color: {self._theme.accent_hover}; color: #ffffff; }}"
        )
        self._new_todo_pri = QtWidgets.QComboBox()
        self._new_todo_pri.setFixedHeight(36)
        self._new_todo_pri.setView(QtWidgets.QListView())
        apply_dialog_dark_palette(self._new_todo_pri, base_bg="#1e293b")
        self._new_todo_pri.setStyleSheet(combo_style)
        self._new_todo_pri.addItem("🟡 Medium (Standard)", "medium")
        self._new_todo_pri.addItem("🔴 High (Urgent)", "high")
        self._new_todo_pri.addItem("🟢 Low (Flexible)", "low")
        add_layout.addWidget(self._new_todo_pri)

        self._new_todo_cat = QtWidgets.QComboBox()
        self._new_todo_cat.setFixedHeight(36)
        self._new_todo_cat.setView(QtWidgets.QListView())
        apply_dialog_dark_palette(self._new_todo_cat, base_bg="#1e293b")
        self._new_todo_cat.setStyleSheet(combo_style)
        self._new_todo_cat.addItems(["General", "Work", "Personal", "Study", "Shopping"])
        add_layout.addWidget(self._new_todo_cat)

        self._add_todo_btn = QtWidgets.QPushButton("+ Add Task")
        self._add_todo_btn.setFixedHeight(36)
        self._add_todo_btn.setMinimumWidth(105)
        self._add_todo_btn.setSizePolicy(QtWidgets.QSizePolicy.Policy.Minimum, QtWidgets.QSizePolicy.Policy.Fixed)
        self._add_todo_btn.setStyleSheet(
            f"QPushButton{{background:{self._theme.accent_hover};color:#fff;font-weight:bold;border:none;border-radius:6px;padding:6px 14px;font-size:12px;}}"
            f"QPushButton:hover{{background:{self._theme.accent_color};}}"
        )
        self._add_todo_btn.clicked.connect(self._on_add_todo)
        add_layout.addWidget(self._add_todo_btn)
        layout.addWidget(add_box)

        self._tabs.addTab(tab, "📝 To-Do List")

    def _build_alarms_tab(self) -> None:
        tab = QtWidgets.QFrame(self)
        tab.setObjectName("alarmsTab")
        tab.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        tab.setAutoFillBackground(True)
        apply_dialog_dark_palette(tab, base_bg=self._theme.dialog_pane_bg, window_bg=self._theme.dialog_pane_bg)
        tab.setStyleSheet(f"QFrame#alarmsTab {{ background: {self._theme.dialog_pane_bg}; border: none; }}")
        layout = QtWidgets.QVBoxLayout(tab)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        # Section 1: Alarms Header
        alm_hdr = QtWidgets.QHBoxLayout()
        self._alm_title = QtWidgets.QLabel("⏰ Active Alarms")
        self._alm_title.setStyleSheet(f"font-size: 14px; font-weight: bold; color: {self._theme.accent_color};")
        alm_hdr.addWidget(self._alm_title)
        alm_hdr.addStretch(1)
        layout.addLayout(alm_hdr)

        # Add Alarm Card with Type + Slide Clock Time Picker
        alm_card = QtWidgets.QFrame()
        alm_card.setObjectName("almAddCard")
        alm_card.setStyleSheet(
            "QFrame#almAddCard { background: #0f172a; border: 1.5px solid #1e293b; border-radius: 10px; }"
        )
        alm_card_layout = QtWidgets.QVBoxLayout(alm_card)
        alm_card_layout.setContentsMargins(10, 10, 10, 10)
        alm_card_layout.setSpacing(10)

        # Row 1: Direct Type Time Input (QLineEdit) + Label + Recurrence + "+ Set Alarm" button
        row1 = QtWidgets.QHBoxLayout()
        row1.setSpacing(8)

        self._alm_time_input = QtWidgets.QLineEdit("07:30")
        self._alm_time_input.setFixedHeight(36)
        self._alm_time_input.setPlaceholderText("07:30")
        self._alm_time_input.setToolTip("Type exact time (e.g. 07:30 or 7:00 AM) or slide the controls below")
        self._alm_time_input.setFixedWidth(115)
        apply_dialog_dark_palette(self._alm_time_input, base_bg="#1e293b")
        self._alm_time_input.setStyleSheet(
            f"QLineEdit {{ background: #1e293b; color: {self._theme.accent_color}; font-size: 16px; font-weight: bold; "
            f"border: 1.5px solid {self._theme.accent_hover}; border-radius: 6px; padding: 4px 8px; selection-background-color: #2563eb; selection-color: #ffffff; }}"
            f"QLineEdit:focus {{ border-color: {self._theme.accent_color}; }}"
        )
        self._alm_time_input.textChanged.connect(self._on_alm_time_typed)
        row1.addWidget(self._alm_time_input)

        self._alm_label_input = QtWidgets.QLineEdit()
        self._alm_label_input.setFixedHeight(36)
        self._alm_label_input.setPlaceholderText("Alarm label (e.g. Morning Wakeup, Standup)...")
        apply_dialog_dark_palette(self._alm_label_input, base_bg="#1e293b")
        self._alm_label_input.setStyleSheet(
            f"QLineEdit {{ background-color: #1e293b; color: #ffffff; border: 1.5px solid #334155; border-radius: 6px; padding: 6px 10px; font-size: 13px; selection-background-color: #2563eb; selection-color: #ffffff; }} "
            f"QLineEdit:focus {{ border-color: {self._theme.accent_color}; color: #ffffff; background-color: #1e293b; }}"
        )
        self._alm_label_input.returnPressed.connect(self._on_add_alarm)
        row1.addWidget(self._alm_label_input, 1)

        alm_combo_style = (
            f"QComboBox {{ background-color: #1e293b; color: #ffffff; border: 1.5px solid #334155; border-radius: 6px; padding: 5px 10px; font-size: 12px; }} "
            f"QComboBox:hover {{ border-color: {self._theme.accent_color}; }} "
            f"QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: top right; width: 22px; border-left: 1px solid #334155; border-top-right-radius: 6px; border-bottom-right-radius: 6px; background-color: #1e293b; }} "
            f"QComboBox QAbstractItemView {{ background-color: #1e293b; color: #ffffff; selection-background-color: {self._theme.accent_hover}; selection-color: #ffffff; border: 1px solid #475569; border-radius: 6px; padding: 4px; outline: none; }} "
            f"QComboBox QAbstractItemView::item {{ color: #ffffff; padding: 6px 12px; min-height: 24px; border-radius: 4px; }} "
            f"QComboBox QAbstractItemView::item:hover {{ background-color: #334155; color: {self._theme.accent_color}; }} "
            f"QComboBox QAbstractItemView::item:selected {{ background-color: {self._theme.accent_hover}; color: #ffffff; }}"
        )
        self._alm_repeat_combo = QtWidgets.QComboBox()
        self._alm_repeat_combo.setFixedHeight(36)
        self._alm_repeat_combo.setView(QtWidgets.QListView())
        apply_dialog_dark_palette(self._alm_repeat_combo, base_bg="#1e293b")
        self._alm_repeat_combo.setStyleSheet(alm_combo_style)
        self._alm_repeat_combo.addItem("Everyday", "all")
        self._alm_repeat_combo.addItem("Weekdays (Mon-Fri)", "weekdays")
        self._alm_repeat_combo.addItem("Weekends (Sat-Sun)", "weekends")
        self._alm_repeat_combo.addItem("Once", "once")
        self._alm_repeat_combo.setFixedWidth(160)
        self._alm_repeat_combo.setSizePolicy(QtWidgets.QSizePolicy.Policy.Minimum, QtWidgets.QSizePolicy.Policy.Fixed)
        row1.addWidget(self._alm_repeat_combo)

        self._add_alm_btn = QtWidgets.QPushButton("+ Set Alarm")
        self._add_alm_btn.setFixedHeight(36)
        self._add_alm_btn.setMinimumWidth(115)
        self._add_alm_btn.setSizePolicy(QtWidgets.QSizePolicy.Policy.Minimum, QtWidgets.QSizePolicy.Policy.Fixed)
        self._add_alm_btn.setStyleSheet(
            f"QPushButton{{background:{self._theme.accent_hover};color:#fff;font-weight:bold;border:none;border-radius:6px;padding:7px 14px;font-size:12px;}}"
            f"QPushButton:hover{{background:{self._theme.accent_color};}}"
        )
        self._add_alm_btn.clicked.connect(self._on_add_alarm)
        row1.addWidget(self._add_alm_btn)
        alm_card_layout.addLayout(row1)

        # Row 2: Sliders section (Hour slider and Minute slider with real-time sync)
        sliders_box = QtWidgets.QFrame()
        sliders_box.setStyleSheet("background: #111827; border: 1px solid #1e293b; border-radius: 6px; padding: 8px;")
        sliders_layout = QtWidgets.QVBoxLayout(sliders_box)
        sliders_layout.setContentsMargins(8, 6, 8, 6)
        sliders_layout.setSpacing(8)

        slider_style = (
            "QSlider::groove:horizontal { height: 6px; background: #1e293b; border-radius: 3px; }"
            f"QSlider::sub-page:horizontal {{ background: {self._theme.accent_hover}; border-radius: 3px; }}"
            f"QSlider::handle:horizontal {{ background: {self._theme.accent_color}; border: 2px solid #ffffff; width: 16px; margin: -5px 0; border-radius: 8px; }}"
            f"QSlider::handle:horizontal:hover {{ background: #ffffff; border-color: {self._theme.accent_color}; }}"
        )

        # Hour slider row
        h_row = QtWidgets.QHBoxLayout()
        self._hour_slider_lbl = QtWidgets.QLabel("Hour: 07 AM")
        self._hour_slider_lbl.setFixedWidth(95)
        self._hour_slider_lbl.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {self._theme.accent_color};")
        h_row.addWidget(self._hour_slider_lbl)

        self._hour_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self._hour_slider.setRange(0, 23)
        self._hour_slider.setValue(7)
        self._hour_slider.setStyleSheet(slider_style)
        self._hour_slider.valueChanged.connect(self._on_slider_time_changed)
        h_row.addWidget(self._hour_slider, 1)
        sliders_layout.addLayout(h_row)

        # Minute slider row
        m_row = QtWidgets.QHBoxLayout()
        self._min_slider_lbl = QtWidgets.QLabel("Min: 30")
        self._min_slider_lbl.setFixedWidth(95)
        self._min_slider_lbl.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {self._theme.accent_color};")
        m_row.addWidget(self._min_slider_lbl)

        self._min_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self._min_slider.setRange(0, 59)
        self._min_slider.setValue(30)
        self._min_slider.setStyleSheet(slider_style)
        self._min_slider.valueChanged.connect(self._on_slider_time_changed)
        m_row.addWidget(self._min_slider, 1)
        sliders_layout.addLayout(m_row)

        alm_card_layout.addWidget(sliders_box)

        # Row 3: Quick Time Presets
        presets_row = QtWidgets.QHBoxLayout()
        presets_row.setSpacing(6)
        p_lbl = QtWidgets.QLabel("Quick Presets:")
        p_lbl.setStyleSheet("font-size: 11px; color: #94a3b8; font-weight: bold;")
        presets_row.addWidget(p_lbl)

        presets = [
            ("☀️ 7:00 AM", 7, 0),
            ("💼 9:00 AM", 9, 0),
            ("🍽️ 1:00 PM", 13, 0),
            ("☕ 5:00 PM", 17, 0),
            ("🌙 10:00 PM", 22, 0),
        ]
        for label, h, m in presets:
            btn = QtWidgets.QPushButton(label)
            btn.setFixedHeight(28)
            btn.setStyleSheet(
                "QPushButton { background: #1e293b; color: #f1f5f9; border: 1px solid #334155; "
                "border-radius: 4px; padding: 2px 10px; font-size: 11px; font-weight: 500; }"
                "QPushButton:hover { background: #334155; color: #38bdf8; border-color: #38bdf8; }"
            )
            btn.clicked.connect(lambda _, h_val=h, m_val=m: self._set_alarm_time(h_val, m_val))
            presets_row.addWidget(btn)

        plus15_btn = QtWidgets.QPushButton("+15m")
        plus15_btn.setFixedHeight(28)
        plus15_btn.setStyleSheet(
            "QPushButton { background: #1e293b; color: #f1f5f9; border: 1px solid #334155; "
            "border-radius: 4px; padding: 2px 10px; font-size: 11px; font-weight: 500; }"
            "QPushButton:hover { background: #334155; color: #38bdf8; border-color: #38bdf8; }"
        )
        plus15_btn.clicked.connect(lambda: self._add_minutes_to_alarm(15))
        presets_row.addWidget(plus15_btn)

        presets_row.addStretch(1)
        alm_card_layout.addLayout(presets_row)

        layout.addWidget(alm_card)

        # Alarms scroll area
        self._alarms_scroll = QtWidgets.QScrollArea()
        self._alarms_scroll.setWidgetResizable(True)
        self._alarms_scroll.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        self._alarms_scroll.viewport().setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        self._alarms_scroll.setStyleSheet(f"background: {self._theme.dialog_pane_bg}; border: none;")
        self._alarms_scroll.viewport().setStyleSheet(f"background: {self._theme.dialog_pane_bg}; border: none;")
        self._alarms_container = QtWidgets.QFrame(self)
        self._alarms_container.setObjectName("alarmsContainer")
        self._alarms_container.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        self._alarms_container.setAutoFillBackground(True)
        apply_dialog_dark_palette(self._alarms_container, base_bg=self._theme.dialog_pane_bg, window_bg=self._theme.dialog_pane_bg)
        self._alarms_container.setStyleSheet(f"QFrame#alarmsContainer {{ background: {self._theme.dialog_pane_bg}; border: none; }}")
        self._alarms_layout = QtWidgets.QVBoxLayout(self._alarms_container)
        self._alarms_layout.setContentsMargins(4, 4, 12, 4)
        self._alarms_layout.setSpacing(6)
        self._alarms_layout.addStretch(1)
        self._alarms_scroll.setWidget(self._alarms_container)
        layout.addWidget(self._alarms_scroll, 1)

        self._tabs.addTab(tab, "⏰ Alarms")

    def _build_reminders_tab(self) -> None:
        tab = QtWidgets.QFrame(self)
        tab.setObjectName("remindersTab")
        tab.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        tab.setAutoFillBackground(True)
        apply_dialog_dark_palette(tab, base_bg=self._theme.dialog_pane_bg, window_bg=self._theme.dialog_pane_bg)
        tab.setStyleSheet(f"QFrame#remindersTab {{ background: {self._theme.dialog_pane_bg}; border: none; }}")
        layout = QtWidgets.QVBoxLayout(tab)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        # Section 2: Reminders Header
        rem_hdr = QtWidgets.QHBoxLayout()
        rem_title = QtWidgets.QLabel("📌 Scheduled Reminders")
        rem_title.setStyleSheet("font-size: 14px; font-weight: bold; color: #a78bfa;")
        rem_hdr.addWidget(rem_title)
        rem_hdr.addStretch(1)
        layout.addLayout(rem_hdr)

        # Add Reminder row
        rem_add_box = QtWidgets.QFrame()
        rem_add_box.setObjectName("remAddBox")
        rem_add_box.setStyleSheet("QFrame#remAddBox { background: #111827; border: 1.5px solid #1e293b; border-radius: 8px; }")
        rem_add_layout = QtWidgets.QVBoxLayout(rem_add_box)
        rem_add_layout.setContentsMargins(10, 10, 10, 10)
        rem_add_layout.setSpacing(8)

        # Input row: Note + When + Set Button
        row1 = QtWidgets.QHBoxLayout()
        row1.setSpacing(8)

        rem_input_style = (
            "QLineEdit { background-color: #1e293b; color: #ffffff; border: 1.5px solid #334155; "
            "border-radius: 6px; padding: 6px 10px; font-size: 13px; selection-background-color: #2563eb; selection-color: #ffffff; } "
            "QLineEdit:focus { border-color: #a78bfa; color: #ffffff; background-color: #1e293b; }"
        )

        self._rem_msg_input = QtWidgets.QLineEdit()
        self._rem_msg_input.setFixedHeight(36)
        self._rem_msg_input.setPlaceholderText("Reminder note (e.g. Drink water, Update work at 5:40 pm)...")
        apply_dialog_dark_palette(self._rem_msg_input, base_bg="#1e293b")
        self._rem_msg_input.setStyleSheet(rem_input_style)
        self._rem_msg_input.textChanged.connect(self._on_rem_msg_changed)
        self._rem_msg_input.returnPressed.connect(self._on_rem_msg_return_pressed)
        row1.addWidget(self._rem_msg_input, 1)

        self._rem_time_input = QtWidgets.QLineEdit()
        self._rem_time_input.setFixedHeight(36)
        self._rem_time_input.setPlaceholderText("When (in 15m, 4:30 pm)...")
        self._rem_time_input.setFixedWidth(165)
        apply_dialog_dark_palette(self._rem_time_input, base_bg="#1e293b")
        self._rem_time_input.setStyleSheet(rem_input_style)
        self._rem_time_input.returnPressed.connect(self._on_add_reminder)
        row1.addWidget(self._rem_time_input)

        rem_btn = QtWidgets.QPushButton("+ Set Reminder")
        rem_btn.setFixedHeight(36)
        rem_btn.setMinimumWidth(130)
        rem_btn.setSizePolicy(QtWidgets.QSizePolicy.Policy.Minimum, QtWidgets.QSizePolicy.Policy.Fixed)
        rem_btn.setStyleSheet(
            "QPushButton{background:#7c3aed;color:#fff;font-weight:bold;border:none;border-radius:6px;padding:6px 14px;font-size:12px;}"
            "QPushButton:hover{background:#6d28d9;}"
        )
        rem_btn.clicked.connect(self._on_add_reminder)
        row1.addWidget(rem_btn)
        rem_add_layout.addLayout(row1)

        # Real-time hint label for detected time
        self._rem_hint_lbl = QtWidgets.QLabel("")
        self._rem_hint_lbl.setStyleSheet("font-size: 11px; color: #a78bfa; font-style: italic; padding-left: 2px;")
        rem_add_layout.addWidget(self._rem_hint_lbl)

        # Row 2: Quick Presets row
        presets_row = QtWidgets.QHBoxLayout()
        presets_row.setSpacing(6)
        p_lbl = QtWidgets.QLabel("Quick Time:")
        p_lbl.setStyleSheet("font-size: 11px; color: #94a3b8; font-weight: bold;")
        presets_row.addWidget(p_lbl)

        rem_presets = [
            ("⏳ +15m", "in 15m"),
            ("⏳ +30m", "in 30m"),
            ("⏰ +1 Hour", "in 1h"),
            ("🌙 Tonight 8 PM", "8:00 pm"),
            ("☀️ Tomorrow 9 AM", "tomorrow 9:00 am"),
        ]
        for label, val in rem_presets:
            btn = QtWidgets.QPushButton(label)
            btn.setFixedHeight(26)
            btn.setStyleSheet(
                "QPushButton { background: #1e293b; color: #c4b5fd; border: 1px solid #4338ca; "
                "border-radius: 4px; padding: 2px 8px; font-size: 11px; font-weight: 500; } "
                "QPushButton:hover { background: #312e81; color: #ffffff; border-color: #7c3aed; }"
            )
            btn.clicked.connect(lambda _, v=val: self._set_reminder_time_preset(v))
            presets_row.addWidget(btn)

        presets_row.addStretch(1)
        rem_add_layout.addLayout(presets_row)
        layout.addWidget(rem_add_box)

        # Reminders scroll area
        self._rems_scroll = QtWidgets.QScrollArea()
        self._rems_scroll.setWidgetResizable(True)
        self._rems_scroll.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        self._rems_scroll.viewport().setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        self._rems_scroll.setStyleSheet(f"background: {self._theme.dialog_pane_bg}; border: none;")
        self._rems_scroll.viewport().setStyleSheet(f"background: {self._theme.dialog_pane_bg}; border: none;")
        self._rems_container = QtWidgets.QFrame(self)
        self._rems_container.setObjectName("remindersContainer")
        self._rems_container.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        self._rems_container.setAutoFillBackground(True)
        apply_dialog_dark_palette(self._rems_container, base_bg=self._theme.dialog_pane_bg, window_bg=self._theme.dialog_pane_bg)
        self._rems_container.setStyleSheet(f"QFrame#remindersContainer {{ background: {self._theme.dialog_pane_bg}; border: none; }}")
        self._rems_layout = QtWidgets.QVBoxLayout(self._rems_container)
        self._rems_layout.setContentsMargins(4, 4, 12, 4)
        self._rems_layout.setSpacing(6)
        self._rems_layout.addStretch(1)
        self._rems_scroll.setWidget(self._rems_container)
        layout.addWidget(self._rems_scroll, 1)

        self._tabs.addTab(tab, "📌 Reminders")

    def _on_alm_time_typed(self, text: str) -> None:
        if self._syncing_time:
            return
        parsed = task_manager.parse_alarm_time(text)
        if parsed:
            try:
                parts = parsed.split(":")
                h, m = int(parts[0]), int(parts[1])
                self._syncing_time = True
                self._hour_slider.setValue(h)
                self._min_slider.setValue(m)
                self._update_slider_labels(h, m)
                self._syncing_time = False
            except Exception:
                pass

    def _on_slider_time_changed(self) -> None:
        if self._syncing_time:
            return
        self._syncing_time = True
        h = self._hour_slider.value()
        m = self._min_slider.value()
        self._alm_time_input.setText(f"{h:02d}:{m:02d}")
        self._update_slider_labels(h, m)
        self._syncing_time = False

    def _update_slider_labels(self, h: int, m: int) -> None:
        am_pm = "AM" if h < 12 else "PM"
        h_12 = h % 12
        if h_12 == 0:
            h_12 = 12
        self._hour_slider_lbl.setText(f"Hour: {h_12:02d} {am_pm}")
        self._min_slider_lbl.setText(f"Min: {m:02d}")

    def _set_alarm_time(self, h: int, m: int) -> None:
        self._syncing_time = True
        self._hour_slider.setValue(h)
        self._min_slider.setValue(m)
        self._alm_time_input.setText(f"{h:02d}:{m:02d}")
        self._update_slider_labels(h, m)
        self._syncing_time = False

    def _add_minutes_to_alarm(self, mins: int) -> None:
        now = datetime.now() + timedelta(minutes=mins)
        self._set_alarm_time(now.hour, now.minute)

    def _set_todo_filter(self, mode: str) -> None:
        self._todo_filter = mode
        self._f_pending_btn.setChecked(mode == "pending")
        self._f_completed_btn.setChecked(mode == "completed")
        self._f_all_btn.setChecked(mode == "all")
        self.refresh_todos()

    def apply_config(self, config: Optional[CharacterConfig] = None) -> None:
        """Apply updated config and dynamic UI theme colors across dialog."""
        if config is not None:
            self._config = config
        self._theme = get_ui_theme(getattr(self._config, "ui_theme", "auto"), character_id=getattr(self._config, "character_id", "lumi"))
        self.setStyleSheet(get_tasks_dialog_qss(self._theme))
        apply_dialog_dark_palette(self, base_bg=self._theme.dialog_pane_bg, window_bg=self._theme.dialog_bg)

        if hasattr(self, "_todo_scroll") and self._todo_scroll:
            self._todo_scroll.setStyleSheet(f"background: {self._theme.dialog_pane_bg}; border: none;")
            self._todo_scroll.viewport().setStyleSheet(f"background: {self._theme.dialog_pane_bg}; border: none;")
        if hasattr(self, "_todo_container") and self._todo_container:
            apply_dialog_dark_palette(self._todo_container, base_bg=self._theme.dialog_pane_bg, window_bg=self._theme.dialog_pane_bg)
            self._todo_container.setStyleSheet(f"QFrame#todoContainer {{ background: {self._theme.dialog_pane_bg}; border: none; }}")
        if hasattr(self, "_alarms_scroll") and self._alarms_scroll:
            self._alarms_scroll.setStyleSheet(f"background: {self._theme.dialog_pane_bg}; border: none;")
            self._alarms_scroll.viewport().setStyleSheet(f"background: {self._theme.dialog_pane_bg}; border: none;")
        if hasattr(self, "_alarms_container") and self._alarms_container:
            apply_dialog_dark_palette(self._alarms_container, base_bg=self._theme.dialog_pane_bg, window_bg=self._theme.dialog_pane_bg)
            self._alarms_container.setStyleSheet(f"QFrame#alarmsContainer {{ background: {self._theme.dialog_pane_bg}; border: none; }}")
        if hasattr(self, "_rems_scroll") and self._rems_scroll:
            self._rems_scroll.setStyleSheet(f"background: {self._theme.dialog_pane_bg}; border: none;")
            self._rems_scroll.viewport().setStyleSheet(f"background: {self._theme.dialog_pane_bg}; border: none;")
        if hasattr(self, "_rems_container") and self._rems_container:
            apply_dialog_dark_palette(self._rems_container, base_bg=self._theme.dialog_pane_bg, window_bg=self._theme.dialog_pane_bg)
            self._rems_container.setStyleSheet(f"QFrame#remindersContainer {{ background: {self._theme.dialog_pane_bg}; border: none; }}")

        if hasattr(self, "_title_lbl"):
            self._title_lbl.setStyleSheet(f"font-size: 17px; font-weight: bold; color: {self._theme.accent_color};")
        if hasattr(self, "_alm_title"):
            self._alm_title.setStyleSheet(f"font-size: 14px; font-weight: bold; color: {self._theme.accent_color};")
        if hasattr(self, "_add_todo_btn"):
            self._add_todo_btn.setStyleSheet(
                f"QPushButton{{background:{self._theme.accent_hover};color:#fff;font-weight:bold;border:none;border-radius:6px;padding:6px 14px;font-size:12px;}}"
                f"QPushButton:hover{{background:{self._theme.accent_color};}}"
            )
        if hasattr(self, "_add_alm_btn"):
            self._add_alm_btn.setStyleSheet(
                f"QPushButton{{background:{self._theme.accent_hover};color:#fff;font-weight:bold;border:none;border-radius:6px;padding:7px 14px;font-size:12px;}}"
                f"QPushButton:hover{{background:{self._theme.accent_color};}}"
            )
        if hasattr(self, "_alm_time_input") and self._alm_time_input:
            apply_dialog_dark_palette(self._alm_time_input, base_bg="#1e293b")
            self._alm_time_input.setStyleSheet(
                f"QLineEdit {{ background: #1e293b; color: {self._theme.accent_color}; font-size: 16px; font-weight: bold; "
                f"border: 1.5px solid {self._theme.accent_hover}; border-radius: 6px; padding: 4px 8px; selection-background-color: #2563eb; selection-color: #ffffff; }}"
                f"QLineEdit:focus {{ border-color: {self._theme.accent_color}; }}"
            )
        if hasattr(self, "_hour_slider_lbl"):
            self._hour_slider_lbl.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {self._theme.accent_color};")
        if hasattr(self, "_min_slider_lbl"):
            self._min_slider_lbl.setStyleSheet(f"font-size: 12px; font-weight: bold; color: {self._theme.accent_color};")
        slider_style = (
            "QSlider::groove:horizontal { height: 6px; background: #1e293b; border-radius: 3px; }"
            f"QSlider::sub-page:horizontal {{ background: {self._theme.accent_hover}; border-radius: 3px; }}"
            f"QSlider::handle:horizontal {{ background: {self._theme.accent_color}; border: 2px solid #ffffff; width: 16px; margin: -5px 0; border-radius: 8px; }}"
            f"QSlider::handle:horizontal:hover {{ background: #ffffff; border-color: {self._theme.accent_color}; }}"
        )
        if hasattr(self, "_hour_slider"):
            self._hour_slider.setStyleSheet(slider_style)
        if hasattr(self, "_min_slider"):
            self._min_slider.setStyleSheet(slider_style)
        if hasattr(self, "_new_todo_input") and self._new_todo_input:
            apply_dialog_dark_palette(self._new_todo_input, base_bg="#1e293b")
            self._new_todo_input.setStyleSheet(
                f"QLineEdit {{ background-color: #1e293b; color: #ffffff; border: 1.5px solid #334155; border-radius: 6px; padding: 6px 10px; font-size: 13px; selection-background-color: #2563eb; selection-color: #ffffff; }} "
                f"QLineEdit:focus {{ border-color: {self._theme.accent_color}; color: #ffffff; background-color: #1e293b; }}"
            )
        if hasattr(self, "_new_todo_pri") and self._new_todo_pri:
            c_style = (
                f"QComboBox {{ background-color: #1e293b; color: #ffffff; border: 1.5px solid #334155; border-radius: 6px; padding: 5px 10px; font-size: 12px; }} "
                f"QComboBox:hover {{ border-color: {self._theme.accent_color}; }} "
                f"QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: top right; width: 22px; border-left: 1px solid #334155; border-top-right-radius: 6px; border-bottom-right-radius: 6px; background-color: #1e293b; }} "
                f"QComboBox QAbstractItemView {{ background-color: #1e293b; color: #ffffff; selection-background-color: {self._theme.accent_hover}; selection-color: #ffffff; border: 1px solid #475569; }}"
            )
            apply_dialog_dark_palette(self._new_todo_pri, base_bg="#1e293b")
            self._new_todo_pri.setStyleSheet(c_style)
            if hasattr(self, "_new_todo_cat") and self._new_todo_cat:
                apply_dialog_dark_palette(self._new_todo_cat, base_bg="#1e293b")
                self._new_todo_cat.setStyleSheet(c_style)
            if hasattr(self, "_alm_repeat_combo") and self._alm_repeat_combo:
                apply_dialog_dark_palette(self._alm_repeat_combo, base_bg="#1e293b")
                self._alm_repeat_combo.setStyleSheet(c_style)
        if hasattr(self, "_alm_label_input") and self._alm_label_input:
            apply_dialog_dark_palette(self._alm_label_input, base_bg="#1e293b")
            self._alm_label_input.setStyleSheet(
                f"QLineEdit {{ background-color: #1e293b; color: #ffffff; border: 1.5px solid #334155; border-radius: 6px; padding: 6px 10px; font-size: 13px; selection-background-color: #2563eb; selection-color: #ffffff; }} "
                f"QLineEdit:focus {{ border-color: {self._theme.accent_color}; color: #ffffff; background-color: #1e293b; }}"
            )
        if hasattr(self, "_rem_msg_input") and self._rem_msg_input:
            rem_input_style = (
                f"QLineEdit {{ background-color: #1e293b; color: #ffffff; border: 1.5px solid #334155; border-radius: 6px; padding: 6px 10px; font-size: 13px; selection-background-color: #2563eb; selection-color: #ffffff; }} "
                f"QLineEdit:focus {{ border-color: #a78bfa; color: #ffffff; background-color: #1e293b; }}"
            )
            apply_dialog_dark_palette(self._rem_msg_input, base_bg="#1e293b")
            self._rem_msg_input.setStyleSheet(rem_input_style)
            if hasattr(self, "_rem_time_input") and self._rem_time_input:
                apply_dialog_dark_palette(self._rem_time_input, base_bg="#1e293b")
                self._rem_time_input.setStyleSheet(rem_input_style)
        self.refresh_data()

    def refresh_data(self) -> None:
        self.refresh_todos()
        self.refresh_alarms()
        self.refresh_reminders()
        self.refresh_pomodoro()

    def refresh_todos(self) -> None:
        while self._todo_layout.count() > 1:
            item = self._todo_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        tm = task_manager.get_task_manager()
        todos = tm.get_todos(self._todo_filter)

        if not todos:
            empty_lbl = QtWidgets.QLabel(f"No {self._todo_filter} tasks found. Type a task below to add one!")
            empty_lbl.setStyleSheet("color:#94a3b8;font-size:12.5px;font-style:italic;padding:18px;text-align:center;")
            self._todo_layout.insertWidget(0, empty_lbl)
            return

        for todo in todos:
            row = QtWidgets.QFrame()
            row.setObjectName("todoRow")
            row.setStyleSheet(
                "QFrame#todoRow { background: #111827; border: 1px solid #1e293b; border-radius: 8px; }"
                "QFrame#todoRow:hover { border-color: #334155; }"
            )
            row_layout = QtWidgets.QHBoxLayout(row)
            row_layout.setContentsMargins(10, 8, 10, 8)
            row_layout.setSpacing(10)

            # Checkbox
            chk = QtWidgets.QCheckBox()
            chk.setChecked(todo.completed)
            chk.toggled.connect(lambda val, t_id=todo.id: self._on_toggle_todo(t_id, val))
            row_layout.addWidget(chk)

            # Priority badge
            pri_info = {
                "high": ("#ef4444", "🔴 HIGH", "Priority: High - Urgent task requiring prompt attention"),
                "low": ("#10b981", "🟢 LOW", "Priority: Low - Flexible task with no strict deadline"),
            }.get(todo.priority, ("#f59e0b", "🟡 MED", "Priority: Medium - Standard priority daily task"))
            pri_col, pri_text, pri_tip = pri_info

            pri_badge = QtWidgets.QLabel(f" {pri_text} ")
            pri_badge.setToolTip(pri_tip)
            pri_badge.setStyleSheet(
                f"background:{pri_col}22;color:{pri_col};border:1px solid {pri_col}66;"
                f"border-radius:4px;font-size:10px;font-weight:bold;padding:2px 5px;"
            )
            row_layout.addWidget(pri_badge)

            # Title
            title_text = f"<s>{html.escape(todo.title)}</s>" if todo.completed else html.escape(todo.title)
            title_lbl = QtWidgets.QLabel(title_text)
            title_lbl.setStyleSheet(f"font-size:13px;{'color:#64748b;' if todo.completed else 'color:#f8fafc;'}")
            row_layout.addWidget(title_lbl, 1)

            # Category tag
            cat_lbl = QtWidgets.QLabel(f"#{todo.category}")
            cat_lbl.setStyleSheet(
                "background: #1e293b; color: #94a3b8; border: 1px solid #334155; "
                "border-radius: 4px; padding: 2px 6px; font-size: 11px;"
            )
            row_layout.addWidget(cat_lbl)

            # High-visibility solid Delete button
            del_btn = QtWidgets.QPushButton("🗑 Delete")
            del_btn.setToolTip("Delete this task")
            del_btn.setFixedHeight(30)
            del_btn.setMinimumWidth(92)
            del_btn.setSizePolicy(QtWidgets.QSizePolicy.Policy.Minimum, QtWidgets.QSizePolicy.Policy.Fixed)
            del_btn.setStyleSheet(
                "QPushButton { background: #dc2626; color: #ffffff; border: none; border-radius: 6px; "
                "font-size: 11px; font-weight: bold; padding: 4px 10px; } "
                "QPushButton:hover { background: #ef4444; } "
                "QPushButton:pressed { background: #b91c1c; }"
            )
            del_btn.clicked.connect(lambda _, t_id=todo.id: self._on_delete_todo(t_id))
            row_layout.addWidget(del_btn)

            self._todo_layout.insertWidget(self._todo_layout.count() - 1, row)

    def refresh_alarms(self) -> None:
        while self._alarms_layout.count() > 1:
            item = self._alarms_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        tm = task_manager.get_task_manager()
        alarms = tm.get_alarms()

        if not alarms:
            empty_lbl = QtWidgets.QLabel("No alarms set. Add one above!")
            empty_lbl.setStyleSheet("color:#94a3b8;font-size:12.5px;font-style:italic;padding:14px;text-align:center;")
            self._alarms_layout.insertWidget(0, empty_lbl)
            return

        for alm in alarms:
            card = QtWidgets.QFrame()
            card.setObjectName("alarmRow")
            card.setStyleSheet(
                "QFrame#alarmRow { background: #111827; border: 1px solid #1e293b; border-radius: 8px; }"
                "QFrame#alarmRow:hover { border-color: #334155; }"
            )
            card_layout = QtWidgets.QHBoxLayout(card)
            card_layout.setContentsMargins(10, 8, 10, 8)
            card_layout.setSpacing(10)

            try:
                dt = datetime.strptime(alm.time_str, "%H:%M")
                display_time = dt.strftime("%I:%M %p")
            except Exception:
                display_time = alm.time_str

            time_lbl = QtWidgets.QLabel(display_time)
            time_lbl.setFixedWidth(80)
            accent = self._theme.accent_color if hasattr(self, "_theme") else "#38bdf8"
            time_lbl.setStyleSheet(f"font-size:15px;font-weight:bold;{'color:' + accent + ';' if alm.enabled else 'color:#64748b;'}")
            card_layout.addWidget(time_lbl)

            lbl = QtWidgets.QLabel(alm.label)
            lbl.setStyleSheet(f"font-size:13px;{'color:#f8fafc;' if alm.enabled else 'color:#64748b;'}")
            card_layout.addWidget(lbl, 1)

            days_str = "Everyday" if "all" in alm.days else (", ".join(alm.days) if alm.days else "Once")
            days_lbl = QtWidgets.QLabel(days_str)
            days_lbl.setStyleSheet("background: #1e293b; color: #94a3b8; border: 1px solid #334155; border-radius: 4px; padding: 2px 6px; font-size: 11px;")
            card_layout.addWidget(days_lbl)

            # Toggle button
            tog_btn = QtWidgets.QPushButton("ON" if alm.enabled else "OFF")
            tog_btn.setFixedSize(54, 28)
            tog_btn.setStyleSheet(
                f"QPushButton {{"
                f"  background: {'#16a34a' if alm.enabled else '#475569'}; color: #ffffff;"
                f"  border: none; border-radius: 14px; font-size: 11px; font-weight: bold;"
                f"}}"
                f"QPushButton:hover {{ background: {'#22c55e' if alm.enabled else '#64748b'}; }}"
            )
            tog_btn.clicked.connect(lambda _, a_id=alm.id: self._on_toggle_alarm(a_id))
            card_layout.addWidget(tog_btn)

            # High-visibility solid Delete button
            del_btn = QtWidgets.QPushButton("🗑 Delete")
            del_btn.setToolTip("Delete this alarm")
            del_btn.setFixedHeight(30)
            del_btn.setMinimumWidth(92)
            del_btn.setSizePolicy(QtWidgets.QSizePolicy.Policy.Minimum, QtWidgets.QSizePolicy.Policy.Fixed)
            del_btn.setStyleSheet(
                "QPushButton { background: #dc2626; color: #ffffff; border: none; border-radius: 6px; "
                "font-size: 11px; font-weight: bold; padding: 4px 10px; } "
                "QPushButton:hover { background: #ef4444; } "
                "QPushButton:pressed { background: #b91c1c; }"
            )
            del_btn.clicked.connect(lambda _, a_id=alm.id: self._on_delete_alarm(a_id))
            card_layout.addWidget(del_btn)

            self._alarms_layout.insertWidget(self._alarms_layout.count() - 1, card)

    def refresh_reminders(self) -> None:
        while self._rems_layout.count() > 1:
            item = self._rems_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        tm = task_manager.get_task_manager()
        rems = tm.get_reminders("pending")

        if not rems:
            empty_lbl = QtWidgets.QLabel("No pending reminders. Set one above!")
            empty_lbl.setStyleSheet("color:#94a3b8;font-size:12.5px;font-style:italic;padding:14px;text-align:center;")
            self._rems_layout.insertWidget(0, empty_lbl)
            return

        for rem in rems:
            card = QtWidgets.QFrame()
            card.setObjectName("reminderRow")
            card.setStyleSheet(
                "QFrame#reminderRow { background: #111827; border: 1px solid #1e293b; border-radius: 8px; }"
                "QFrame#reminderRow:hover { border-color: #334155; }"
            )
            card_layout = QtWidgets.QHBoxLayout(card)
            card_layout.setContentsMargins(10, 8, 10, 8)
            card_layout.setSpacing(10)

            msg_lbl = QtWidgets.QLabel(rem.message)
            msg_lbl.setStyleSheet("font-size:13px;color:#f8fafc;")
            card_layout.addWidget(msg_lbl, 1)

            target_iso = rem.snoozed_until or rem.due_time
            try:
                target_dt = datetime.fromisoformat(target_iso)
                diff = target_dt - datetime.now()
                if diff.total_seconds() > 0:
                    mins = int(diff.total_seconds() // 60)
                    time_txt = f"in {mins}m" if mins < 60 else f"in {mins // 60}h {mins % 60}m"
                else:
                    time_txt = "due now"
            except Exception:
                time_txt = target_iso

            time_lbl = QtWidgets.QLabel(time_txt)
            time_lbl.setStyleSheet("color:#a78bfa;font-size:11px;font-weight:bold;")
            card_layout.addWidget(time_lbl)

            snooze_btn = QtWidgets.QPushButton("⏳ 5m")
            snooze_btn.setFixedSize(55, 28)
            snooze_btn.setStyleSheet(
                "QPushButton { background: #1e293b; color: #38bdf8; border: 1px solid #0284c7; border-radius: 6px; font-size: 11px; font-weight: bold; } "
                "QPushButton:hover { background: #0284c7; color: #ffffff; }"
            )
            snooze_btn.clicked.connect(lambda _, r_id=rem.id: self._on_snooze_reminder(r_id))
            card_layout.addWidget(snooze_btn)

            done_btn = QtWidgets.QPushButton("✓ Done")
            done_btn.setFixedSize(65, 28)
            done_btn.setStyleSheet(
                "QPushButton { background: #16a34a; color: #ffffff; border: none; border-radius: 6px; font-size: 11px; font-weight: bold; } "
                "QPushButton:hover { background: #22c55e; }"
            )
            done_btn.clicked.connect(lambda _, r_id=rem.id: self._on_dismiss_reminder(r_id))
            card_layout.addWidget(done_btn)

            # High-visibility solid Delete button
            del_btn = QtWidgets.QPushButton("🗑 Delete")
            del_btn.setToolTip("Delete this reminder")
            del_btn.setFixedHeight(30)
            del_btn.setMinimumWidth(92)
            del_btn.setSizePolicy(QtWidgets.QSizePolicy.Policy.Minimum, QtWidgets.QSizePolicy.Policy.Fixed)
            del_btn.setStyleSheet(
                "QPushButton { background: #dc2626; color: #ffffff; border: none; border-radius: 6px; "
                "font-size: 11px; font-weight: bold; padding: 4px 10px; } "
                "QPushButton:hover { background: #ef4444; } "
                "QPushButton:pressed { background: #b91c1c; }"
            )
            del_btn.clicked.connect(lambda _, r_id=rem.id: self._on_delete_reminder(r_id))
            card_layout.addWidget(del_btn)

            self._rems_layout.insertWidget(self._rems_layout.count() - 1, card)

    def _on_add_todo(self) -> None:
        title = self._new_todo_input.text().strip()
        if not title:
            return
        pri_raw = str(self._new_todo_pri.currentData() or self._new_todo_pri.currentText()).lower()
        if "high" in pri_raw:
            pri = "high"
        elif "low" in pri_raw:
            pri = "low"
        else:
            pri = "medium"
        cat = self._new_todo_cat.currentText().strip() or "general"
        task_manager.get_task_manager().add_todo(title, priority=pri, category=cat)
        self._new_todo_input.clear()
        self.refresh_todos()
        self._set_footer_status(f"Added task '{title}'.", "success")
        if self._on_data_changed:
            self._on_data_changed()

    def _on_toggle_todo(self, todo_id: str, completed: bool) -> None:
        tm = task_manager.get_task_manager()
        for t in tm.todos:
            if t.id == todo_id:
                t.completed = completed
                t.completed_at = datetime.now().isoformat() if completed else None
                tm.save()
                break
        self.refresh_todos()
        if self._on_data_changed:
            self._on_data_changed()

    def _on_delete_todo(self, todo_id: str) -> None:
        task_manager.get_task_manager().delete_todo(todo_id)
        self.refresh_todos()
        self._set_footer_status("Task deleted.", "info")
        if self._on_data_changed:
            self._on_data_changed()

    def _clear_completed_todos(self) -> None:
        task_manager.get_task_manager().clear_completed_todos()
        self.refresh_todos()
        self._set_footer_status("Cleared completed tasks.", "info")
        if self._on_data_changed:
            self._on_data_changed()

    def _on_add_alarm(self) -> None:
        raw_time = self._alm_time_input.text().strip()
        if not raw_time:
            return
        t_str = task_manager.parse_alarm_time(raw_time)
        if not t_str:
            self._set_footer_status("Invalid alarm time format. Use HH:MM or AM/PM (e.g. 07:30).", "error")
            return
        lbl = self._alm_label_input.text().strip() or "Alarm"

        repeat_mode = "all"
        if hasattr(self, "_alm_repeat_combo"):
            repeat_mode = self._alm_repeat_combo.currentData() or "all"
        if repeat_mode == "weekdays":
            days = ["Mon", "Tue", "Wed", "Thu", "Fri"]
        elif repeat_mode == "weekends":
            days = ["Sat", "Sun"]
        elif repeat_mode == "once":
            days = [task_manager.DAYS_OF_WEEK[datetime.now().weekday()]]
        else:
            days = ["all"]

        task_manager.get_task_manager().add_alarm(t_str, label=lbl, days=days)
        self._alm_label_input.clear()
        self.refresh_alarms()
        self._set_footer_status(f"Alarm set for {t_str} ({lbl}).", "success")
        if self._on_data_changed:
            self._on_data_changed()

    def _on_toggle_alarm(self, alarm_id: str) -> None:
        task_manager.get_task_manager().toggle_alarm(alarm_id)
        self.refresh_alarms()
        if self._on_data_changed:
            self._on_data_changed()

    def _on_delete_alarm(self, alarm_id: str) -> None:
        task_manager.get_task_manager().delete_alarm(alarm_id)
        self.refresh_alarms()
        self._set_footer_status("Alarm deleted.", "info")
        if self._on_data_changed:
            self._on_data_changed()

    def _set_reminder_time_preset(self, val: str) -> None:
        self._rem_time_input.setText(val)
        rem_input_style = (
            "QLineEdit { background-color: #1e293b; color: #ffffff; border: 1.5px solid #334155; "
            "border-radius: 6px; padding: 6px 10px; font-size: 13px; selection-background-color: #2563eb; selection-color: #ffffff; } "
            "QLineEdit:focus { border-color: #a78bfa; color: #ffffff; background-color: #1e293b; }"
        )
        self._rem_time_input.setStyleSheet(rem_input_style)
        if not self._rem_msg_input.text().strip():
            self._rem_msg_input.setFocus()
        else:
            self._rem_time_input.setFocus()

    def _on_rem_msg_changed(self, text: str) -> None:
        t = text.strip()
        if not t:
            if hasattr(self, "_rem_hint_lbl"):
                self._rem_hint_lbl.setText("")
            return
        _, split_time = task_manager.split_reminder_text_and_time(t)
        check_time = split_time or t
        dt, _ = task_manager.parse_natural_datetime(check_time)
        if dt and hasattr(self, "_rem_hint_lbl"):
            t_str = dt.strftime("%I:%M %p").lstrip("0")
            d_str = "today" if dt.date() == datetime.now().date() else ("tomorrow" if (dt.date() - datetime.now().date()).days == 1 else dt.strftime("%b %d"))
            self._rem_hint_lbl.setText(f"💡 Detected time: {d_str} at {t_str} (Press Enter or click + Set Reminder)")
        elif hasattr(self, "_rem_hint_lbl"):
            self._rem_hint_lbl.setText("")

    def _on_rem_msg_return_pressed(self) -> None:
        msg = self._rem_msg_input.text().strip()
        t_expr = self._rem_time_input.text().strip()
        if t_expr:
            self._on_add_reminder()
            return
        if msg:
            _, split_time = task_manager.split_reminder_text_and_time(msg)
            if split_time:
                self._on_add_reminder()
                return
            dt_direct, _ = task_manager.parse_natural_datetime(msg)
            if dt_direct:
                self._on_add_reminder()
                return
        self._rem_time_input.setFocus()
        self._set_footer_status("⏰ Please type when to remind you (e.g. 'in 15m', '5:40 pm') or click a quick preset.", "warning")

    def _on_add_reminder(self) -> None:
        msg = self._rem_msg_input.text().strip()
        t_expr = self._rem_time_input.text().strip()

        if not msg and not t_expr:
            self._set_footer_status("⚠️ Please type a reminder note (e.g. 'Call doctor at 5:00 pm').", "warning")
            self._rem_msg_input.setFocus()
            return

        # If user entered message with embedded time and left When blank:
        if msg and not t_expr:
            split_msg, split_time = task_manager.split_reminder_text_and_time(msg)
            if split_time:
                msg = split_msg or "Reminder"
                t_expr = split_time
            else:
                dt_direct, rec_direct = task_manager.parse_natural_datetime(msg)
                if dt_direct:
                    t_expr = msg
                    msg = "Reminder"
                else:
                    self._set_footer_status("⚠️ Please specify when to remind you in 'When' (or click a quick preset like +15m).", "warning")
                    self._rem_time_input.setFocus()
                    self._rem_time_input.setStyleSheet(
                        "QLineEdit { background-color: #1e293b; color: #ffffff; border: 2px solid #f59e0b; "
                        "border-radius: 6px; padding: 6px 10px; font-size: 13px; selection-background-color: #2563eb; selection-color: #ffffff; }"
                    )
                    return
        elif not msg and t_expr:
            # User might have typed the full reminder inside the When box
            split_msg, split_time = task_manager.split_reminder_text_and_time(t_expr)
            if split_time and split_msg and split_msg != "Reminder":
                msg = split_msg
                t_expr = split_time
            else:
                msg = "Reminder"
        elif msg and t_expr:
            # If note itself still has the time appended, strip it out cleanly
            split_msg, split_time = task_manager.split_reminder_text_and_time(msg)
            if split_time and split_msg:
                msg = split_msg

        dt, rec = task_manager.parse_natural_datetime(t_expr)
        if not dt:
            self._set_footer_status(f"⚠️ Unrecognized time '{t_expr}'. Try 'in 15m', '5:40 pm', or 'tomorrow 9am'.", "error")
            self._rem_time_input.setFocus()
            self._rem_time_input.setStyleSheet(
                "QLineEdit { background-color: #1e293b; color: #ffffff; border: 2px solid #ef4444; "
                "border-radius: 6px; padding: 6px 10px; font-size: 13px; selection-background-color: #2563eb; selection-color: #ffffff; }"
            )
            return

        task_manager.get_task_manager().add_reminder(msg, due_time=dt, recurrence=rec)
        self._rem_msg_input.clear()
        self._rem_time_input.clear()
        if hasattr(self, "_rem_hint_lbl"):
            self._rem_hint_lbl.setText("")
        rem_input_style = (
            "QLineEdit { background-color: #1e293b; color: #ffffff; border: 1.5px solid #334155; "
            "border-radius: 6px; padding: 6px 10px; font-size: 13px; selection-background-color: #2563eb; selection-color: #ffffff; } "
            "QLineEdit:focus { border-color: #a78bfa; color: #ffffff; background-color: #1e293b; }"
        )
        self._rem_time_input.setStyleSheet(rem_input_style)
        self.refresh_reminders()
        time_display = dt.strftime("%I:%M %p").lstrip("0")
        day_display = "today" if dt.date() == datetime.now().date() else ("tomorrow" if (dt.date() - datetime.now().date()).days == 1 else dt.strftime("%b %d"))
        rec_info = f" ({rec})" if rec != "none" else ""
        self._set_footer_status(f"✅ Reminder scheduled for {day_display} at {time_display}{rec_info}: '{msg}'", "success")
        if self._on_data_changed:
            self._on_data_changed()

    def _on_snooze_reminder(self, reminder_id: str) -> None:
        task_manager.get_task_manager().snooze_reminder(reminder_id, minutes=5)
        self.refresh_reminders()
        self._set_footer_status("Reminder snoozed 5m.", "info")
        if self._on_data_changed:
            self._on_data_changed()

    def _on_dismiss_reminder(self, reminder_id: str) -> None:
        task_manager.get_task_manager().dismiss_reminder(reminder_id)
        self.refresh_reminders()
        self._set_footer_status("Reminder completed.", "success")
        if self._on_data_changed:
            self._on_data_changed()

    def _on_delete_reminder(self, reminder_id: str) -> None:
        task_manager.get_task_manager().delete_reminder(reminder_id)
        self.refresh_reminders()
        self._set_footer_status("Reminder deleted.", "info")
        if self._on_data_changed:
            self._on_data_changed()

    def set_tab(self, tab_name: str) -> None:
        """Switch to a specific tab by name."""
        mapping = {"todo": 0, "alarms": 1, "reminders": 2, "pomodoro": 3}
        idx = mapping.get(tab_name.lower())
        if idx is not None and idx < self._tabs.count():
            self._tabs.setCurrentIndex(idx)

    # ------------------------------------------------------------------------
    # Tab 4: Pomodoro Focus Timer
    # ------------------------------------------------------------------------

    def _build_pomodoro_tab(self) -> None:
        tab = QtWidgets.QFrame(self)
        tab.setObjectName("pomodoroTab")
        tab.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        tab.setAutoFillBackground(True)
        apply_dialog_dark_palette(tab, base_bg=self._theme.dialog_pane_bg, window_bg=self._theme.dialog_pane_bg)
        tab.setStyleSheet(f"QFrame#pomodoroTab {{ background: {self._theme.dialog_pane_bg}; border: none; }}")
        layout = QtWidgets.QVBoxLayout(tab)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(14)

        # Header
        hdr = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("🍅 Pomodoro Focus Timer")
        title.setStyleSheet("font-size: 15px; font-weight: bold; color: #f59e0b;")
        hdr.addWidget(title)
        hdr.addStretch(1)
        layout.addLayout(hdr)

        # Focus Card
        card = QtWidgets.QFrame()
        card.setStyleSheet(
            "QFrame { background: #111827; border: 1.5px solid #1e293b; border-radius: 12px; padding: 14px; }"
        )
        card_layout = QtWidgets.QVBoxLayout(card)
        card_layout.setContentsMargins(16, 14, 16, 14)
        card_layout.setSpacing(14)
        card_layout.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

        # Status badge
        self._pomo_badge = QtWidgets.QLabel("🎯 Ready to Focus")
        self._pomo_badge.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._pomo_badge.setStyleSheet(
            "background: rgba(56, 189, 248, 0.15); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.4); "
            "border-radius: 12px; font-size: 12px; font-weight: bold; padding: 4px 14px;"
        )
        card_layout.addWidget(self._pomo_badge, 0, QtCore.Qt.AlignmentFlag.AlignCenter)

        # Digital Countdown Label
        self._pomo_timer_lbl = QtWidgets.QLabel("25:00")
        self._pomo_timer_lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._pomo_timer_lbl.setStyleSheet(
            "font-family: 'Consolas', 'Courier New', monospace; font-size: 52px; font-weight: bold; "
            "color: #38bdf8; background: transparent; border: none; padding: 4px 0;"
        )
        card_layout.addWidget(self._pomo_timer_lbl, 0, QtCore.Qt.AlignmentFlag.AlignCenter)

        # Stats label
        self._pomo_stats_lbl = QtWidgets.QLabel("Cycle 1 · 0 sessions completed today")
        self._pomo_stats_lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._pomo_stats_lbl.setStyleSheet("color: #94a3b8; font-size: 12px; background: transparent; border: none;")
        card_layout.addWidget(self._pomo_stats_lbl, 0, QtCore.Qt.AlignmentFlag.AlignCenter)

        # Presets row
        preset_row = QtWidgets.QHBoxLayout()
        preset_row.setSpacing(8)
        preset_row.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        preset_lbl = QtWidgets.QLabel("Duration:")
        preset_lbl.setStyleSheet("color: #cbd5e1; font-size: 12px; font-weight: bold;")
        preset_row.addWidget(preset_lbl)

        for duration in (15, 25, 45, 50):
            btn = QtWidgets.QPushButton(f"{duration}m")
            btn.setFixedSize(50, 28)
            btn.setStyleSheet(
                "QPushButton { background: #1e293b; color: #38bdf8; border: 1px solid #334155; border-radius: 6px; font-weight: bold; font-size: 11px; } "
                "QPushButton:hover { background: #0284c7; color: #ffffff; }"
            )
            btn.clicked.connect(lambda _, d=duration: self._on_set_pomodoro_duration(d))
            preset_row.addWidget(btn)
        card_layout.addLayout(preset_row)

        # Action Buttons row
        action_row = QtWidgets.QHBoxLayout()
        action_row.setSpacing(10)
        action_row.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

        self._pomo_start_btn = QtWidgets.QPushButton("▶ Start Focus")
        self._pomo_start_btn.setFixedSize(115, 34)
        self._pomo_start_btn.setStyleSheet(
            "QPushButton { background: #16a34a; color: #ffffff; border: none; border-radius: 6px; font-size: 12px; font-weight: bold; } "
            "QPushButton:hover { background: #22c55e; }"
        )
        self._pomo_start_btn.clicked.connect(self._on_start_pomodoro)
        action_row.addWidget(self._pomo_start_btn)

        self._pomo_pause_btn = QtWidgets.QPushButton("⏸ Pause")
        self._pomo_pause_btn.setFixedSize(90, 34)
        self._pomo_pause_btn.setStyleSheet(
            "QPushButton { background: #d97706; color: #ffffff; border: none; border-radius: 6px; font-size: 12px; font-weight: bold; } "
            "QPushButton:hover { background: #f59e0b; }"
        )
        self._pomo_pause_btn.clicked.connect(self._on_toggle_pause_pomodoro)
        action_row.addWidget(self._pomo_pause_btn)

        self._pomo_stop_btn = QtWidgets.QPushButton("⏹ Reset")
        self._pomo_stop_btn.setFixedSize(90, 34)
        self._pomo_stop_btn.setStyleSheet(
            "QPushButton { background: #475569; color: #ffffff; border: none; border-radius: 6px; font-size: 12px; font-weight: bold; } "
            "QPushButton:hover { background: #64748b; }"
        )
        self._pomo_stop_btn.clicked.connect(self._on_stop_pomodoro)
        action_row.addWidget(self._pomo_stop_btn)

        card_layout.addLayout(action_row)
        layout.addWidget(card)
        layout.addStretch(1)

        self._tabs.addTab(tab, "🍅 Pomodoro")

    def refresh_pomodoro(self) -> None:
        """Update Pomodoro countdown label and status badge."""
        if not hasattr(self, "_pomo_timer_lbl"):
            return
        tm = task_manager.get_task_manager()
        st = tm.get_pomodoro_status()
        self._pomo_timer_lbl.setText(st["remaining_formatted"])
        self._pomo_stats_lbl.setText(
            f"Cycle {st['current_cycle']} · {st['total_completed_cycles']} completed today"
        )
        if st["status"] == "idle":
            self._pomo_badge.setText("🎯 Ready to Focus")
            self._pomo_badge.setStyleSheet(
                "background: rgba(56, 189, 248, 0.15); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.4); "
                "border-radius: 12px; font-size: 12px; font-weight: bold; padding: 4px 14px;"
            )
            self._pomo_start_btn.setText("▶ Start Focus")
            self._pomo_pause_btn.setEnabled(False)
        elif st["status"] == "work":
            paused_str = " (Paused)" if st["is_paused"] else ""
            self._pomo_badge.setText(f"🔥 Focus Session{paused_str}")
            self._pomo_badge.setStyleSheet(
                "background: rgba(239, 68, 68, 0.15); color: #f87171; border: 1px solid rgba(239, 68, 68, 0.4); "
                "border-radius: 12px; font-size: 12px; font-weight: bold; padding: 4px 14px;"
            )
            self._pomo_start_btn.setText("Restart")
            self._pomo_pause_btn.setEnabled(True)
            self._pomo_pause_btn.setText("▶ Resume" if st["is_paused"] else "⏸ Pause")
        elif st["status"] == "break":
            paused_str = " (Paused)" if st["is_paused"] else ""
            self._pomo_badge.setText(f"☕ Short Break{paused_str}")
            self._pomo_badge.setStyleSheet(
                "background: rgba(34, 197, 94, 0.15); color: #4ade80; border: 1px solid rgba(34, 197, 94, 0.4); "
                "border-radius: 12px; font-size: 12px; font-weight: bold; padding: 4px 14px;"
            )
            self._pomo_start_btn.setText("Skip Break")
            self._pomo_pause_btn.setEnabled(True)
            self._pomo_pause_btn.setText("▶ Resume" if st["is_paused"] else "⏸ Pause")

    def _on_start_pomodoro(self) -> None:
        tm = task_manager.get_task_manager()
        tm.start_pomodoro()
        self.refresh_pomodoro()
        self._footer_lbl.setText("Pomodoro focus session started!")
        if self._on_data_changed:
            self._on_data_changed()

    def _on_set_pomodoro_duration(self, duration: int) -> None:
        tm = task_manager.get_task_manager()
        tm.start_pomodoro(work_minutes=duration)
        self.refresh_pomodoro()
        self._footer_lbl.setText(f"Focus timer set to {duration} minutes.")
        if self._on_data_changed:
            self._on_data_changed()

    def _on_toggle_pause_pomodoro(self) -> None:
        tm = task_manager.get_task_manager()
        st = tm.get_pomodoro_status()
        if st["is_paused"]:
            tm.resume_pomodoro()
            self._footer_lbl.setText("Pomodoro resumed.")
        else:
            tm.pause_pomodoro()
            self._footer_lbl.setText("Pomodoro paused.")
        self.refresh_pomodoro()
        if self._on_data_changed:
            self._on_data_changed()

    def _on_stop_pomodoro(self) -> None:
        tm = task_manager.get_task_manager()
        tm.stop_pomodoro()
        self.refresh_pomodoro()
        self._footer_lbl.setText("Pomodoro timer reset.")
        if self._on_data_changed:
            self._on_data_changed()


# ============================================================
# CONTROLLER / APPLICATION ORCHESTRATOR
# ============================================================

class DesktopCompanionApp(QtCore.QObject):
    _confirm_requested = QtCore.Signal(str, str, str, object, object)
    _clipboard_requested = QtCore.Signal(str, str, object, object, object)
    _cricket_ticker_data_ready = QtCore.Signal(dict)

    def __init__(self, app: QtWidgets.QApplication, config: CharacterConfig):
        super().__init__()
        self._app = app
        self._config = config
        self._bot_lock = threading.Lock()
        self._pending_events_lock = threading.Lock()
        self._pending_events: List[threading.Event] = []
        self._active_confirm_box: Optional[QtWidgets.QMessageBox] = None
        self._worker_thread: Optional[QtCore.QThread] = None
        self._worker: Optional[StreamWorker] = None
        self._briefing_thread: Optional[QtCore.QThread] = None
        self._briefing_worker: Optional[WakeBriefingWorker] = None
        self._startup_wake_timer: Optional[QtCore.QTimer] = None
        self._last_wake_monotonic = -1e9

        self._confirm_requested.connect(
            self._on_confirm_requested, QtCore.Qt.ConnectionType.QueuedConnection
        )
        self._clipboard_requested.connect(
            self._on_clipboard_requested, QtCore.Qt.ConnectionType.QueuedConnection
        )
        self._cricket_ticker_data_ready.connect(
            self._on_cricket_ticker_data_ready, QtCore.Qt.ConnectionType.QueuedConnection
        )

        self._bot = chatbot.Chatbot(
            chatbot.ChatbotConfig(
                provider=config.provider,
                model_name=config.model_name,
                thinking_level=config.thinking_level,
                temperature=config.temperature,
                max_tokens=int(getattr(config, "max_tokens", 8192)),
                use_tools=config.use_tools,
                enable_system_tools=bool(config.enable_system_tools),
                system_policy=self._build_system_policy(config),
                api_policy=self._build_api_policy(config),
                system_prompt=build_effective_system_prompt(
                    config.character_name,
                    config.personality_prompt,
                    config.use_tools,
                    enable_system_tools=config.enable_system_tools,
                    allow_all_drives=bool(config.allow_all_user_folders),
                    memories=memory_manager.load_memories(),
                    enable_long_term_memory=bool(getattr(config, "enable_long_term_memory", True)),
                ),
            )
        )

        self._tts_manager = TextToSpeechManager()
        self._tts_manager.set_speed(getattr(config, "tts_speed", 1.0))
        global _GLOBAL_TTS_MANAGER
        _GLOBAL_TTS_MANAGER = self._tts_manager
        self._active_narrate_btn: Optional[QtWidgets.QPushButton] = None
        self._prompt_requested_narration: bool = False
        self._voice_input = voice_input.VoiceInputManager(model_size="small")
        self._wake_listener = voice_input.WakeWordListener(model_size="tiny")
        self._alexa_reply_pending: bool = False
        self._alexa_followup_mode: bool = False
        self._session_manager = chat_sessions.ChatSessionManager(
            _resolve_history_file().parent / "chat_sessions",
            legacy_history_file=_resolve_history_file(),
        )

        self.character = CharacterWidget(config)
        self.wakeup_bubble = WakeupBubbleWidget(config.character_name)
        theme = get_ui_theme(getattr(config, "ui_theme", "auto"), character_id=getattr(config, "character_id", "lumi"))
        self.cricket_ticker = CricketTickerWidget(config.character_name, theme=theme)
        self.popup = ChatPopupWindow(config)
        self._load_chat_history()
        self._tray = self._create_tray_icon()

        # Wire character signals
        self.character.clicked.connect(self.toggle_popup)
        self.character.greet_requested.connect(self.greet_now)
        self.character.moved.connect(self._on_character_moved)
        self.character.sprite_dropped.connect(self._on_sprite_changed)
        self.character.size_change_requested.connect(self._on_size_changed)
        self.character.open_settings_requested.connect(self.open_settings)
        self.character.avatar_gallery_requested.connect(self.open_avatar_gallery)
        self.character.avatar_preset_requested.connect(self.switch_character_preset)
        self.character.clear_chat_requested.connect(self.clear_conversation)
        self.character.system_tools_toggled.connect(self.toggle_system_tools)
        self.character.all_drives_toggled.connect(self.toggle_all_drives)
        self.character.voice_toggled.connect(self.toggle_voice_replies)
        self.character.cricket_ticker_toggled.connect(self.toggle_cricket_ticker)
        self.character.provider_change_requested.connect(self.switch_provider)
        self.character.tasks_requested.connect(self.open_tasks_dialog)
        self.character.pomodoro_requested.connect(self.open_pomodoro_tab)
        self.character.snip_requested.connect(self.start_screen_snipping)
        self.character.reset_pos_requested.connect(self.reset_position)
        self.character.hide_requested.connect(self.hide_character)
        self.character.quit_requested.connect(self.quit_app)
        self.wakeup_bubble.chat_requested.connect(self._on_wakeup_bubble_clicked)

        # Wire cricket ticker signals
        self.cricket_ticker.score_clicked.connect(self._on_ticker_score_clicked)
        self.cricket_ticker.refresh_requested.connect(self._fetch_cricket_ticker_data)
        self.cricket_ticker.dismissed.connect(self._on_ticker_dismissed)
        self.cricket_ticker.match_selected.connect(self._on_ticker_match_selected)
        self.cricket_ticker.view_all_requested.connect(self._on_ticker_view_all_requested)

        # Wire popup signals
        self.popup.send_message.connect(self.send_user_message)
        self.popup.send_message_with_images.connect(lambda txt, imgs: self.send_user_message(txt, images=imgs))
        self.popup.snip_requested.connect(self.start_screen_snipping)
        self.popup.pomodoro_requested.connect(self.open_pomodoro_tab)
        self.popup.stop_requested.connect(self.stop_streaming)
        self.popup.clear_requested.connect(self.clear_conversation)
        self.popup.settings_requested.connect(self.open_settings)
        self.popup.tasks_requested.connect(self.open_tasks_dialog)
        self.popup.briefing_requested.connect(self.fetch_live_briefing)
        self.popup.mock_mode_requested.connect(lambda: self.switch_provider("mock"))
        self.popup.provider_switch_requested.connect(
            lambda p, m: self.switch_provider(p, m or None)
        )
        self.popup.enable_web_tools_requested.connect(lambda: self.toggle_web_tools(True))
        self.popup.voice_toggled.connect(self._on_popup_voice_toggled)
        self.popup.narrate_requested.connect(self._on_narrate_requested)
        self.popup.narrate_pause_toggled.connect(self._on_narrate_pause_toggled)
        self.popup.narrate_stop_requested.connect(self._on_narrate_stop_requested)
        self.popup.narrate_speed_changed.connect(self._on_narrate_speed_changed)
        self.popup.mic_toggled.connect(self._on_mic_toggled)
        self.popup.new_chat_requested.connect(self._on_new_chat_requested)
        self.popup.session_selected.connect(self._on_session_selected)
        self.popup.session_renamed.connect(self._on_session_renamed)
        self.popup.session_deleted.connect(self._on_session_deleted)
        self.popup.session_search_changed.connect(self._on_session_search_changed)
        self.popup.alexa_mode_toggled.connect(self.toggle_alexa_mode)

        self._mic_shortcut = QtGui.QShortcut(QtGui.QKeySequence("Ctrl+Shift+M"), self.popup)
        self._mic_shortcut.activated.connect(self._on_mic_toggled)
        if getattr(config, "alexa_mode_enabled", False):
            QtCore.QTimer.singleShot(1500, lambda: self.toggle_alexa_mode(True, silent=True))

        # Alert popup & tasks dialog
        self._alert_popup: Optional[AlertNotificationPopup] = None
        self._tasks_dialog: Optional[TasksDialog] = None
        self._snipper: Optional[ScreenSnippingOverlay] = None

        # 60-second background timer for live cricket scores
        self._cricket_timer = QtCore.QTimer(self.character)
        self._cricket_timer.setInterval(60000)
        self._cricket_timer.timeout.connect(self._fetch_cricket_ticker_data)
        if getattr(config, "cricket_ticker_enabled", True):
            self._cricket_timer.start()
            QtCore.QTimer.singleShot(1000, self._show_cricket_ticker)
            QtCore.QTimer.singleShot(1500, self._fetch_cricket_ticker_data)

        # 1-second background timer checking for Pomodoro ticks, due alarms and reminders
        self._reminder_timer = QtCore.QTimer(self.character)
        self._reminder_timer.setInterval(1000)
        self._reminder_timer.timeout.connect(self._check_reminders_and_alarms)
        self._reminder_timer.start()

        # Keyboard shortcut Ctrl+Shift+S for Screen Snipping
        self._snip_shortcut = QtGui.QShortcut(QtGui.QKeySequence("Ctrl+Shift+S"), self.character)
        self._snip_shortcut.activated.connect(self.start_screen_snipping)

        # Single-instance listener
        self._instance_guard: Optional[SingleInstanceGuard] = None

        # Global Windows hotkey (Ctrl+Shift+Space) + Windows power resume wake-up hook
        self._hotkey_filter = WindowsHotkeyFilter(
            self.summon_from_hotkey,
            on_system_resume=self._on_system_resume,
        )
        if config.hotkey_enabled:
            self._hotkey_filter.register()
        if sys.platform == "win32":
            self._app.installNativeEventFilter(self._hotkey_filter)

        self._restore_or_default_position()

    def _create_tray_icon(self) -> QtWidgets.QSystemTrayIcon:
        tray = QtWidgets.QSystemTrayIcon(
            QtGui.QIcon(draw_pet_pixmap(64, self._config.sprite_path, self._config.character_id)),
            self,
        )
        tray.setToolTip(f"{self._config.character_name} Desktop Companion (Ctrl+Shift+Space)")

        menu = QtWidgets.QMenu(self.character)
        menu.addAction("Show / Toggle Chat", self.summon_from_hotkey)
        menu.addAction("Greet Me / Daily Topics", self.greet_now)
        menu.addAction("📋 Tasks & Reminders...", self.open_tasks_dialog)
        menu.addAction("Show Character", self.show_character)
        menu.addAction("Customize Character...", self.open_settings)
        menu.addAction("Choose Character Avatar (Gallery)...", self.open_avatar_gallery)

        avatar_menu = menu.addMenu("Switch Character Avatar")
        for pid, preset in CHARACTER_PRESETS.items():
            pa = avatar_menu.addAction(f"{preset.name} ({preset.category})")
            pa.setCheckable(True)
            pa.setChecked(self._config.character_id == pid and not self._config.sprite_path)
            pa.triggered.connect(lambda _=False, p_id=pid: self.switch_character_preset(p_id))

        menu.addAction("Reset Position", self.reset_position)
        menu.addSeparator()
        menu.addAction("Quit", self.quit_app)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        return tray

    def _on_tray_activated(self, reason: QtWidgets.QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QtWidgets.QSystemTrayIcon.ActivationReason.Trigger,
            QtWidgets.QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.summon_from_hotkey()

    def start(self, startup_launch: bool = False) -> None:
        self.character.show()
        if getattr(self._config, "cricket_ticker_enabled", True) and hasattr(self, "cricket_ticker"):
            self._show_cricket_ticker()
        if self._config.wake_greeting_enabled:
            delay_ms = 2500 if startup_launch else 150
            self._startup_wake_timer = QtCore.QTimer(self)
            self._startup_wake_timer.setSingleShot(True)
            self._startup_wake_timer.timeout.connect(
                lambda: self.trigger_wake_greeting(open_chat=self._config.wake_open_chat, system_resume=False)
            )
            self._startup_wake_timer.start(delay_ms)
        else:
            self.character.show_speech_bubble(
                f"Hi! I'm {self._config.character_name}. Click me or press Ctrl+Shift+Space!"
            )

    def _restore_or_default_position(self) -> None:
        screen = QtGui.QGuiApplication.primaryScreen()
        geo = screen.availableGeometry() if screen else QtCore.QRect(0, 0, 1280, 720)
        if self._config.window_pos and len(self._config.window_pos) == 2:
            x, y = int(self._config.window_pos[0]), int(self._config.window_pos[1])
            x = max(geo.left(), min(geo.right() - self.character.width(), x))
            y = max(geo.top(), min(geo.bottom() - self.character.height(), y))
            self.character.move(x, y)
        else:
            self.reset_position()

    def reset_position(self) -> None:
        screen = QtGui.QGuiApplication.primaryScreen()
        geo = screen.availableGeometry() if screen else QtCore.QRect(0, 0, 1280, 720)
        x = geo.right() - self.character.width() - 24
        y = geo.bottom() - self.character.height() - 18
        self.character.move(x, y)
        self._config.window_pos = [x, y]
        self._config.save()
        if self.popup.isVisible():
            self._position_popup_near_character()
        if self.wakeup_bubble.isVisible():
            self.wakeup_bubble.reposition_near(self.character.frameGeometry())
        if hasattr(self, "cricket_ticker") and self.cricket_ticker.isVisible():
            p_geo = self.popup.frameGeometry() if self.popup.isVisible() else None
            self.cricket_ticker.reposition_near(self.character.frameGeometry(), popup_geo=p_geo)

    def _on_character_moved(self, x: int, y: int) -> None:
        self._config.window_pos = [x, y]
        self._config.save()
        if self.popup.isVisible() and not self.popup.is_pinned():
            self._position_popup_near_character()
        if self.wakeup_bubble.isVisible():
            self.wakeup_bubble.reposition_near(self.character.frameGeometry())
        if hasattr(self, "cricket_ticker") and self.cricket_ticker.isVisible():
            p_geo = self.popup.frameGeometry() if self.popup.isVisible() else None
            self.cricket_ticker.reposition_near(self.character.frameGeometry(), popup_geo=p_geo)

    def _position_popup_near_character(self) -> None:
        char_geo = self.character.frameGeometry()
        screen = QtGui.QGuiApplication.screenAt(char_geo.center()) or QtGui.QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else QtCore.QRect(0, 0, 1280, 720)

        pw, ph = self.popup.width(), self.popup.height()
        if ph > avail.height() - 24:
            self.popup.resize(pw, max(380, avail.height() - 32))
            ph = self.popup.height()

        # Prefer left side if character is on right half of screen
        if char_geo.center().x() > avail.center().x():
            px = char_geo.left() - pw - 6
        else:
            px = char_geo.right() + 6
        if px < avail.left():
            px = avail.left() + 8
        if px + pw > avail.right():
            px = avail.right() - pw - 8

        py = char_geo.bottom() - ph
        if py < avail.top() + 8:
            py = avail.top() + 8
        if py + ph > avail.bottom() - 8:
            py = avail.bottom() - ph - 8

        self.popup.move(px, py)
        if hasattr(self, "cricket_ticker") and self.cricket_ticker.isVisible():
            self.cricket_ticker.reposition_near(char_geo, popup_geo=self.popup.frameGeometry())

    def show_character(self) -> None:
        self.character.show()
        self.character.raise_()
        if getattr(self._config, "cricket_ticker_enabled", True) and hasattr(self, "cricket_ticker"):
            self._show_cricket_ticker()

    def hide_character(self) -> None:
        self.wakeup_bubble.hide()
        self.popup.hide()
        if hasattr(self, "cricket_ticker"):
            self.cricket_ticker.hide()
        self.character.hide()
        self._tray.showMessage(
            self._config.character_name,
            "Still running in the tray. Press Ctrl+Shift+Space or click the tray icon anytime.",
            QtWidgets.QSystemTrayIcon.MessageIcon.Information,
            2500,
        )

    def toggle_popup(self) -> None:
        if self.popup.isVisible():
            self.popup.hide_animated()
        else:
            self.wakeup_bubble.hide()
            self.show_character()
            self._position_popup_near_character()
            self.popup.show_animated()

    def summon_from_hotkey(self) -> None:
        if not self.character.isVisible():
            self.wakeup_bubble.hide()
            self.show_character()
            self._position_popup_near_character()
            self.popup.show_animated()
        else:
            self.toggle_popup()

    def trigger_wake_greeting(
        self,
        open_chat: Optional[bool] = None,
        system_resume: bool = False,
        override_config: Optional[CharacterConfig] = None,
        force_briefing: bool = False,
    ) -> None:
        """Display Lumi's wake-up greeting bubble and interactive daily-topic card."""
        cfg = override_config or self._config
        self._last_wake_monotonic = time.monotonic()
        self.show_character()
        self.character.set_state("happy")
        self.popup.reset_wake_dismissed()

        data = build_wake_greeting_data(cfg, system_resume=system_resume)
        self.character.show_speech_bubble(data["bubble_text"], duration_ms=10000)
        self.wakeup_bubble.set_character_name(cfg.character_name)
        self.wakeup_bubble.show_for_character(
            self.character.frameGeometry(),
            data["bubble_text"],
            duration_ms=12000,
        )

        self.popup.show_wake_greeting(data, include_briefing_placeholder=False)
        should_open = cfg.wake_open_chat if open_chat is None else bool(open_chat)
        if should_open:
            self._position_popup_near_character()
            self.popup.show_passive()

        if force_briefing or (cfg.wake_auto_fetch_briefing and cfg.use_tools):
            self.fetch_live_briefing(override_config=cfg)

    def greet_now(self) -> None:
        """Manual trigger (context menu / tray) to greet and open daily topics immediately."""
        self.trigger_wake_greeting(open_chat=True, system_resume=False)
        self.popup.focus_input()

    def _on_wakeup_bubble_clicked(self) -> None:
        self.show_character()
        self._position_popup_near_character()
        self.popup.show()
        self.popup.focus_input()

    def _on_system_resume(self) -> None:
        """Respond to Windows Sleep/Hibernate resume subject to cooldown."""
        if not self._config.wake_greeting_enabled or not self._config.wake_on_system_resume:
            return
        cooldown_sec = max(60, int(self._config.wake_resume_cooldown_minutes) * 60)
        if (time.monotonic() - self._last_wake_monotonic) < cooldown_sec:
            return
        self.trigger_wake_greeting(open_chat=self._config.wake_open_chat, system_resume=True)

    def fetch_live_briefing(self, override_config: Optional[CharacterConfig] = None) -> None:
        """Fetch live summaries for enabled daily topics on a background thread."""
        if self._briefing_thread is not None and self._briefing_thread.isRunning():
            return
        cfg = override_config or self._config
        if self.popup._wake_briefing_browser is None:
            self.popup.reset_wake_dismissed()
            self.popup.show_wake_greeting(build_wake_greeting_data(cfg), include_briefing_placeholder=True)
        else:
            self.popup.set_wake_briefing_loading()

        thread = QtCore.QThread(self)
        worker = WakeBriefingWorker(cfg)
        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.briefing_ready.connect(self.popup.set_wake_briefing_markdown)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._on_briefing_thread_finished)

        self._briefing_thread = thread
        self._briefing_worker = worker
        thread.start()

    def _on_briefing_thread_finished(self) -> None:
        self._briefing_thread = None
        self._briefing_worker = None

    def _resolved_allowed_roots(self, cfg: CharacterConfig) -> List[Path]:
        roots = [
            Path(p).expanduser()
            for p in (cfg.allowed_folders or [])
            if str(p).strip()
        ]
        return roots or system_tools.default_allowed_dirs()

    def _confirm_proxy_fn(self) -> Any:
        weak_self = weakref.ref(self)

        def _confirm_proxy(title: str, detail: str, risk: str) -> bool:
            owner = weak_self()
            return owner._confirm_on_ui(title, detail, risk) if owner is not None else False

        return _confirm_proxy

    def _build_api_policy(self, cfg: CharacterConfig) -> api_tools.ApiToolsPolicy:
        return api_tools.ApiToolsPolicy(
            confirm_callback=self._confirm_proxy_fn(),
            allowed_roots=self._resolved_allowed_roots(cfg),
            allow_all_non_system=bool(cfg.allow_all_user_folders),
        )

    def _build_system_policy(self, cfg: CharacterConfig) -> system_tools.SystemToolsPolicy:
        roots = self._resolved_allowed_roots(cfg)
        # Use weakref proxies so ChatbotConfig -> policy never keeps a
        # strong reference cycle back to DesktopCompanionApp (QObject).
        weak_self = weakref.ref(self)

        def _clipboard_proxy(action: str, text: str, paths: List[str]) -> str:
            owner = weak_self()
            return (
                owner._clipboard_on_ui(action, text, paths)
                if owner is not None
                else "Error: Desktop companion is closed."
            )

        return system_tools.SystemToolsPolicy(
            enabled=bool(cfg.enable_system_tools),
            allowed_roots=roots,
            allow_all_non_system=bool(cfg.allow_all_user_folders),
            confirm_destructive=True,
            confirm_app_launch=bool(cfg.confirm_app_launch),
            confirm_callback=self._confirm_proxy_fn(),
            clipboard_callback=_clipboard_proxy,
        )

    def _dispatch_ui_sync(
        self,
        direct_fn: Any,
        signal: QtCore.SignalInstance,
        *args: Any,
        default_result: Any = None,
    ) -> Any:
        """Run a UI callback synchronously from either the GUI thread or a worker QThread."""
        if QtCore.QThread.currentThread() == self.thread():
            return direct_fn(*args)
        result_box: Dict[str, Any] = {"value": default_result}
        done = threading.Event()
        with self._pending_events_lock:
            self._pending_events.append(done)
        try:
            signal.emit(*args, result_box, done)
            done.wait(timeout=120.0)
        finally:
            with self._pending_events_lock:
                if done in self._pending_events:
                    self._pending_events.remove(done)
        return result_box["value"]

    def _confirm_on_ui(self, title: str, detail: str, risk: str) -> bool:
        return bool(
            self._dispatch_ui_sync(
                self._prompt_confirm_dialog,
                self._confirm_requested,
                title,
                detail,
                risk,
                default_result=False,
            )
        )

    def _clipboard_on_ui(self, action: str, text: str, paths: List[str]) -> str:
        return str(
            self._dispatch_ui_sync(
                self._exec_clipboard_ui,
                self._clipboard_requested,
                action,
                text,
                paths,
                default_result="Cancelled.",
            )
        )

    @QtCore.Slot(str, str, str, object, object)
    def _on_confirm_requested(
        self,
        title: str,
        detail: str,
        risk: str,
        result_box: Dict[str, Any],
        done: threading.Event,
    ) -> None:
        try:
            if not done.is_set():
                result_box["value"] = self._prompt_confirm_dialog(title, detail, risk)
        finally:
            done.set()

    @QtCore.Slot(str, str, object, object, object)
    def _on_clipboard_requested(
        self,
        action: str,
        text: str,
        paths: Any,
        result_box: Dict[str, Any],
        done: threading.Event,
    ) -> None:
        try:
            if not done.is_set():
                result_box["value"] = self._exec_clipboard_ui(action, text, list(paths or []))
        finally:
            done.set()

    def _prompt_confirm_dialog(self, title: str, detail: str, risk: str) -> bool:
        parent = (
            self.popup
            if self.popup.isVisible()
            else (self.character if self.character.isVisible() else None)
        )
        box = QtWidgets.QMessageBox(parent)
        box.setWindowTitle(f"Allow {self._config.character_name}?")
        if risk in ("destructive", "overwrite"):
            box.setIcon(QtWidgets.QMessageBox.Icon.Warning)
        else:
            box.setIcon(QtWidgets.QMessageBox.Icon.Question)
        box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        box.setText(title)
        box.setInformativeText(detail)
        allow_btn = box.addButton("Allow", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        deny_btn = box.addButton("Deny", QtWidgets.QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(deny_btn)
        box.setWindowFlags(box.windowFlags() | QtCore.Qt.WindowType.WindowStaysOnTopHint)
        self._active_confirm_box = box
        try:
            box.exec()
            return box.clickedButton() == allow_btn
        finally:
            if self._active_confirm_box is box:
                self._active_confirm_box = None
            box.deleteLater()

    def _exec_clipboard_ui(self, action: str, text: str, paths: List[str]) -> str:
        QtWidgets.QApplication.processEvents()
        cb = QtWidgets.QApplication.clipboard()
        if cb is None:
            return "Error: Clipboard is unavailable."
        if action == "get":
            mime = cb.mimeData()
            if mime is not None and mime.hasUrls():
                urls = [u.toLocalFile() or u.toString() for u in mime.urls()]
                txt = cb.text()
                if urls and not txt:
                    return "Clipboard files:\n" + "\n".join(urls)
                if urls and txt:
                    return f"Clipboard text:\n{txt}\nClipboard files:\n" + "\n".join(urls)
            content = cb.text()
            if not content and getattr(self, "_last_copied_files", None):
                return "Clipboard files:\n" + "\n".join(self._last_copied_files)
            return content if content else "(Clipboard is empty)"
        if action == "set":
            cb.setText(text)
            QtWidgets.QApplication.processEvents()
            return f"Copied {len(text)} character(s) to clipboard."
        if action == "copy_files":
            self._last_copied_files = list(paths)
            mime = QtCore.QMimeData()
            mime.setUrls([QtCore.QUrl.fromLocalFile(p) for p in paths])
            mime.setText("\n".join(paths))
            cb.setMimeData(mime)
            cb.setText("\n".join(paths))
            QtWidgets.QApplication.processEvents()
            return (
                f"Copied {len(paths)} file/folder path(s) to Windows clipboard "
                "(ready for Ctrl+V paste)."
            )
        return f"Error: Unsupported clipboard action '{action}'."

    def toggle_web_tools(self, enabled: bool) -> None:
        self._config.use_tools = bool(enabled)
        self._apply_updated_config(self._config)
        state = "enabled" if self._config.use_tools else "disabled"
        self.character.show_speech_bubble(f"Web & API Tools {state}!")

    def toggle_system_tools(self, enabled: bool) -> None:
        self._config.enable_system_tools = bool(enabled)
        self._apply_updated_config(self._config)
        state = "enabled" if self._config.enable_system_tools else "disabled"
        self.character.show_speech_bubble(f"PC & File Control {state}!")

    def toggle_all_drives(self, enabled: bool) -> None:
        self._config.allow_all_user_folders = bool(enabled)
        if enabled and not self._config.enable_system_tools:
            self._config.enable_system_tools = True
        self._apply_updated_config(self._config)
        label = (
            "All-Drive Control ON!"
            if self._config.allow_all_user_folders
            else "Restricted to Allowed Folders!"
        )
        self.character.show_speech_bubble(label)

    def _apply_updated_config(self, new_cfg: CharacterConfig, refresh_keys: bool = False) -> None:
        self._config = new_cfg
        self._config.save()
        with self._bot_lock:
            if refresh_keys:
                self._bot.config.api_key = None
            self._bot.reconfigure(
                provider=new_cfg.provider,
                model_name=new_cfg.model_name,
                thinking_level=new_cfg.thinking_level,
                temperature=new_cfg.temperature,
                use_tools=new_cfg.use_tools,
                enable_system_tools=bool(new_cfg.enable_system_tools),
                system_policy=self._build_system_policy(new_cfg),
                api_policy=self._build_api_policy(new_cfg),
                system_prompt=build_effective_system_prompt(
                    new_cfg.character_name,
                    new_cfg.personality_prompt,
                    new_cfg.use_tools,
                    enable_system_tools=new_cfg.enable_system_tools,
                    allow_all_drives=bool(new_cfg.allow_all_user_folders),
                    memories=memory_manager.load_memories(),
                    enable_long_term_memory=bool(getattr(new_cfg, "enable_long_term_memory", True)),
                ),
            )
        theme = get_ui_theme(getattr(new_cfg, "ui_theme", "auto"), character_id=getattr(new_cfg, "character_id", "lumi"))
        if hasattr(self, "cricket_ticker"):
            self.cricket_ticker.apply_theme(theme)
            if not getattr(new_cfg, "cricket_ticker_enabled", True):
                self.cricket_ticker.hide()
            elif self.character.isVisible():
                self._fetch_cricket_ticker_data()
        self.character.apply_config(new_cfg)
        self.wakeup_bubble.set_character_name(new_cfg.character_name)
        self.popup.apply_config(new_cfg)
        if getattr(self, "_tasks_dialog", None) is not None:
            self._tasks_dialog.apply_config(new_cfg)
        self._tray.setIcon(QtGui.QIcon(draw_pet_pixmap(64, new_cfg.sprite_path, new_cfg.character_id)))
        self._tray.setToolTip(f"{new_cfg.character_name} Desktop Companion (Ctrl+Shift+Space)")
        if self.popup.isVisible() and not self.popup.is_pinned():
            self._position_popup_near_character()
        if self.wakeup_bubble.isVisible():
            self.wakeup_bubble.reposition_near(self.character.frameGeometry())
        if hasattr(self, "cricket_ticker") and self.cricket_ticker.isVisible():
            self.cricket_ticker.reposition_near(self.character.frameGeometry())

    def _on_size_changed(self, new_size: int) -> None:
        clamped = max(40, min(260, int(new_size)))
        self._config.character_size = clamped
        self._config.save()
        self.character.apply_config(self._config)
        self.character.show_speech_bubble(f"Size: {clamped}px", duration_ms=1500)
        if self.popup.isVisible() and not self.popup.is_pinned():
            self._position_popup_near_character()
        if self.wakeup_bubble.isVisible():
            self.wakeup_bubble.reposition_near(self.character.frameGeometry())
        if hasattr(self, "cricket_ticker") and self.cricket_ticker.isVisible():
            self.cricket_ticker.reposition_near(self.character.frameGeometry())

    def _on_sprite_changed(self, path: str) -> None:
        self._config.sprite_path = path
        self._apply_updated_config(self._config)
        self.character.set_state("happy")
        self.character.show_speech_bubble("New look applied!")

    def switch_provider(self, provider: str, model_name: Optional[str] = None) -> None:
        self._config.provider = provider
        chosen_model = (model_name or "").strip() or chatbot.default_model_for_provider(provider)
        if provider == "ollama" and not model_name:
            installed = chatbot.list_ollama_models(timeout=0.35)
            if installed and chosen_model not in installed:
                chosen_model = installed[0]
        self._config.model_name = chosen_model
        self._apply_updated_config(self._config)
        self.character.show_speech_bubble(f"Switched to {provider} ({chosen_model})!")

    def open_avatar_gallery(self) -> None:
        dlg = AvatarGalleryDialog(
            self.popup if self.popup.isVisible() else self.character,
            current_character_id=self._config.character_id,
            ui_theme=self._config.ui_theme,
        )
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            preset, sync_persona = dlg.get_selected_preset()
            self.switch_character_preset(preset.id, update_persona=sync_persona)

    def switch_character_preset(self, preset_id: str, update_persona: bool = True) -> None:
        preset = get_character_preset(preset_id)
        self._config.character_id = preset.id
        self._config.sprite_path = ""
        self._config.character_name = preset.name
        if update_persona and preset.personality_prompt:
            self._config.personality_prompt = preset.personality_prompt
        self._config.ui_theme = "auto"
        self._apply_updated_config(self._config)
        self.character.set_state("happy")
        quote = preset.theme_quote or f"I am {preset.name}!"
        self.character.show_speech_bubble(quote, duration_ms=3500)

    def open_settings(self) -> None:
        dlg = SettingsDialog(self._config, self.popup if self.popup.isVisible() else self.character)
        dlg.preview_wake_requested.connect(
            lambda: self.trigger_wake_greeting(open_chat=True, override_config=dlg.updated_config())
        )
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            keys_changed = dlg.apply_system_changes()
            self._apply_updated_config(dlg.updated_config(), refresh_keys=keys_changed)
            if hasattr(self, "_wake_listener"):
                self.toggle_alexa_mode(bool(getattr(self._config, "alexa_mode_enabled", False)), silent=True)
            self.character.set_state("happy")
            self.character.show_speech_bubble(f"Updated! I'm {self._config.character_name}.")

    def open_tasks_dialog(self) -> None:
        """Open the interactive Tasks, Alarms & Reminders management dialog."""
        if self._tasks_dialog is None:
            self._tasks_dialog = TasksDialog(
                parent=self.popup if self.popup.isVisible() else self.character,
                config=self._config,
                on_data_changed=self._on_tasks_data_changed,
            )
        self._tasks_dialog.refresh_data()
        self._tasks_dialog.show()
        self._tasks_dialog.raise_()
        self._tasks_dialog.activateWindow()

    def open_pomodoro_tab(self) -> None:
        """Open tasks dialog directly to the Pomodoro Focus tab."""
        self.open_tasks_dialog()
        if self._tasks_dialog:
            self._tasks_dialog.set_tab("pomodoro")

    def start_screen_snipping(self) -> None:
        """Trigger fullscreen interactive region capture for AI Vision."""
        self._snipper = ScreenSnippingOverlay()
        self._snipper.snipped.connect(self._on_screen_snipped)
        self._snipper.show()

    def _on_screen_snipped(self, b64_img: str) -> None:
        """Handle captured screen snip and attach to chat popup."""
        self.popup.attach_screenshot(b64_img)
        self.popup.show()
        self.popup.raise_()
        self.popup.activateWindow()
        self.character.show_speech_bubble("📸 Snipped! Ask me anything about this image.", duration_ms=4000)

    def _on_tasks_data_changed(self) -> None:
        if hasattr(self, "popup") and self.popup:
            self.popup.apply_config(self._config)

    def _check_reminders_and_alarms(self) -> None:
        try:
            tm = task_manager.get_task_manager()

            # 1. Tick Pomodoro focus session clock
            pomo_ev = tm.tick_pomodoro(1)
            if pomo_ev.get("event") == "work_completed":
                self._on_pomodoro_work_completed()
            elif pomo_ev.get("event") == "break_completed":
                self._on_pomodoro_break_completed()

            # 2. Check due reminders and alarms
            due_rems, due_alms = tm.check_due_items()
            for rem in due_rems:
                self._trigger_reminder_alert(rem)
            for alm in due_alms:
                self._trigger_alarm_alert(alm)
        except Exception:
            pass

    def _on_pomodoro_work_completed(self) -> None:
        self.character.show()
        self.character.set_state("happy")
        self.character.show_speech_bubble(
            "🎉 Focus session completed!\nTime for a 5-minute break. Awesome work!", duration_ms=8000
        )
        play_alert_sound("alarm", enabled=getattr(self._config, "alert_sound_enabled", True))
        if getattr(self._config, "voice_alarm_enabled", True) and getattr(self._config, "alert_sound_enabled", True):
            speak_voice_briefing("Focus session completed! Great job. Time for a well-deserved break.")
        if self._tasks_dialog and self._tasks_dialog.isVisible():
            self._tasks_dialog.refresh_pomodoro()

    def _on_pomodoro_break_completed(self) -> None:
        self.character.show()
        self.character.set_state("happy")
        self.character.show_speech_bubble(
            "☕ Break finished!\nReady for your next focus session when you are.", duration_ms=7000
        )
        play_alert_sound("reminder", enabled=getattr(self._config, "alert_sound_enabled", True))
        if getattr(self._config, "voice_alarm_enabled", True) and getattr(self._config, "alert_sound_enabled", True):
            speak_voice_briefing("Break is over! Ready for your next focus session.")
        if self._tasks_dialog and self._tasks_dialog.isVisible():
            self._tasks_dialog.refresh_pomodoro()

    def _trigger_reminder_alert(self, rem: Any) -> None:
        self.character.show()
        self.character.set_state("happy")
        self.character.show_speech_bubble(f"⏰ Reminder: {rem.message}", duration_ms=9000)

        if self._alert_popup:
            self._alert_popup.close()
        preset = get_character_preset(self._config.character_id)
        self._alert_popup = AlertNotificationPopup(
            title="⏰ Reminder",
            message=rem.message,
            target_id=rem.id,
            is_alarm=False,
            accent_color=preset.accent_color,
            sound_enabled=getattr(self._config, "alert_sound_enabled", True),
            on_done=lambda: task_manager.get_task_manager().dismiss_reminder(rem.id),
            on_snooze=lambda mins: self._snooze_reminder(rem.id, mins),
        )
        self._position_alert_popup(self._alert_popup)
        self._alert_popup.show()

    def _trigger_alarm_alert(self, alm: Any) -> None:
        self.character.show()
        self.character.set_state("happy")

        # Construct Voice Morning Briefing
        tm = task_manager.get_task_manager()
        summary = tm.get_daily_summary()
        pending_cnt = summary["pending_todo_count"]
        now_dt = datetime.now()
        greeting = "Good morning!" if now_dt.hour < 12 else ("Good afternoon!" if now_dt.hour < 17 else "Good evening!")
        time_str = now_dt.strftime("%I:%M %p").lstrip("0")
        task_info = f"You have {pending_cnt} pending task{'s' if pending_cnt != 1 else ''} scheduled for today." if pending_cnt > 0 else "Your to-do list is all clear today."
        briefing_text = f"{greeting} It's {time_str}. {task_info}"

        if getattr(self._config, "voice_alarm_enabled", True) and getattr(self._config, "alert_sound_enabled", True):
            speak_voice_briefing(f"{alm.label}! {briefing_text}")

        self.character.show_speech_bubble(f"🚨 {alm.label} ({alm.time_str})!\n{briefing_text}", duration_ms=10000)

        if self._alert_popup:
            self._alert_popup.close()
        self._alert_popup = AlertNotificationPopup(
            title="🚨 Alarm Ringing!",
            message=f"{alm.label} ({alm.time_str})\n{briefing_text}",
            target_id=alm.id,
            is_alarm=True,
            accent_color="#ef4444",
            sound_enabled=getattr(self._config, "alert_sound_enabled", True),
            sound_theme=getattr(self._config, "alarm_sound_theme", "digital_beep"),
            custom_sound_path=getattr(self._config, "custom_alarm_sound_path", ""),
            on_done=lambda: setattr(alm, "status", "dismissed"),
            on_snooze=lambda mins: self._snooze_alarm(alm, mins),
        )
        self._position_alert_popup(self._alert_popup)
        self._alert_popup.show()

    def _snooze_reminder(self, rem_id: str, minutes: int = 5) -> None:
        task_manager.get_task_manager().snooze_reminder(rem_id, minutes=minutes)
        self.character.show_speech_bubble(f"Snoozed for {minutes} min!", duration_ms=4000)

    def _snooze_alarm(self, alm: Any, minutes: int = 5) -> None:
        snooze_dt = datetime.now() + timedelta(minutes=minutes)
        task_manager.get_task_manager().add_reminder(f"Snoozed Alarm: {alm.label}", due_time=snooze_dt)
        self.character.show_speech_bubble(f"Alarm snoozed {minutes}m!", duration_ms=4000)

    def _position_alert_popup(self, popup: QtWidgets.QWidget) -> None:
        char_rect = self.character.geometry()
        screen = QtGui.QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else QtCore.QRect(0, 0, 1920, 1080)
        x = char_rect.left() - popup.width() - 10
        if x < avail.left():
            x = char_rect.right() + 10
        y = max(avail.top() + 10, min(char_rect.top(), avail.bottom() - popup.height() - 10))
        popup.move(x, y)

    def _save_chat_history(self) -> None:
        if not getattr(self._config, "persist_chat_history", True):
            return
        try:
            with self._bot_lock:
                history = list(self._bot.history)
            max_msgs = max(5, int(getattr(self._config, "max_saved_history_messages", 50)))
            if len(history) > max_msgs:
                history = history[-max_msgs:]
            records = []
            for m in history:
                if not getattr(m, "content", None):
                    continue
                records.append({
                    "role": m.role,
                    "content": m.content,
                    "thoughts": getattr(m, "thoughts", "") or "",
                })
            if hasattr(self, "_session_manager"):
                sid = self._session_manager.get_active_session_id()
                self._session_manager.save_messages(sid, records, auto_title=True)
                self._refresh_sessions_ui()
            hist_path = _resolve_history_file()
            hist_path.parent.mkdir(parents=True, exist_ok=True)
            hist_path.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def _load_session_into_ui(self, session_id: str, announce: str = "") -> None:
        if not hasattr(self, "_session_manager"):
            return
        records = self._session_manager.load_messages(session_id)
        with self._bot_lock:
            self._bot.reset_history()
            self.popup.clear_messages()
            count = 0
            for item in records:
                role = item.get("role", "user")
                content = item.get("content", "")
                thoughts = item.get("thoughts", "")
                if not content:
                    continue
                self._bot.history.append(chatbot.Message(role=role, content=content, thoughts=thoughts))
                if role == "user":
                    self.popup.add_user_message(content)
                elif role == "assistant":
                    self.popup.add_assistant_message(content)
                count += 1
        if announce:
            self.popup.add_system_note(announce)
        elif count > 0:
            meta = self._session_manager.get_session(session_id)
            title = meta.title if meta else "Saved Chat"
            self.popup.add_system_note(f"Loaded '{title}' ({count} messages).")
        else:
            self.popup.add_system_note("Started a fresh conversation.")
        self._refresh_sessions_ui()

    def _refresh_sessions_ui(self, query: str = "") -> None:
        if not hasattr(self, "_session_manager"):
            return
        sessions = self._session_manager.list_sessions(query=query)
        active_id = self._session_manager.get_active_session_id()
        self.popup.populate_sessions(sessions, active_id)

    def _load_chat_history(self) -> None:
        if not getattr(self._config, "persist_chat_history", True):
            return
        try:
            if hasattr(self, "_session_manager"):
                active_id = self._session_manager.get_active_session_id()
                records = self._session_manager.load_messages(active_id)
                if records:
                    self._load_session_into_ui(active_id, announce=f"Resumed conversation ({len(records)} messages).")
                else:
                    self._refresh_sessions_ui()
                return
        except Exception:
            pass

    def _on_new_chat_requested(self) -> None:
        if self._worker_thread is not None and self._worker_thread.isRunning():
            return
        self._on_narrate_stop_requested()
        self._save_chat_history()
        meta = self._session_manager.create_session("New Chat")
        self._load_session_into_ui(meta.id, announce="Started a new chat.")
        self.popup.close_chats_drawer()

    def _on_session_selected(self, session_id: str) -> None:
        if self._worker_thread is not None and self._worker_thread.isRunning():
            return
        if session_id == self._session_manager.get_active_session_id():
            return
        self._on_narrate_stop_requested()
        self._save_chat_history()
        self._session_manager.set_active_session_id(session_id)
        self._load_session_into_ui(session_id)

    def _on_session_renamed(self, session_id: str, new_title: str) -> None:
        if self._session_manager.rename_session(session_id, new_title):
            self._refresh_sessions_ui(self.popup._session_search_edit.text())

    def _on_session_deleted(self, session_id: str) -> None:
        if self._worker_thread is not None and self._worker_thread.isRunning():
            return
        new_active = self._session_manager.delete_session(session_id)
        self._load_session_into_ui(new_active)

    def _on_session_search_changed(self, query: str) -> None:
        self._refresh_sessions_ui(query)

    def clear_conversation(self) -> None:
        self._on_narrate_stop_requested()
        if self._worker_thread is not None and self._worker_thread.isRunning():
            return
        with self._bot_lock:
            self._bot.reset_history()
        if hasattr(self, "_session_manager"):
            sid = self._session_manager.get_active_session_id()
            self._session_manager.save_messages(sid, [], auto_title=False)
            self._refresh_sessions_ui()
        hist_path = _resolve_history_file()
        if hist_path.exists():
            try:
                hist_path.write_text("[]", encoding="utf-8")
            except Exception:
                pass
        self.popup.clear_messages()
        self.popup.add_system_note("Conversation cleared.")

    def send_user_message(self, prompt: str, images: Optional[List[str]] = None) -> None:
        if hasattr(self, "_tts_manager"):
            self._tts_manager.stop()
        if self._active_narrate_btn is not None:
            self._reset_narrate_btn(self._active_narrate_btn)
            self._active_narrate_btn = None
        if self._worker_thread is not None and self._worker_thread.isRunning():
            return

        low = (prompt or "").lower()
        # Check for direct movement/emote commands (chat or Alexa voice)
        if not images and len(low.split()) <= 6:
            action_map = [
                (("dance", "do a dance", "start dancing"), "dance"),
                (("jump", "do a jump", "leap"), "jump"),
                (("go to sleep", "sleep", "take a nap"), "sleep"),
                (("sit down", "sit"), "sit"),
                (("play with me", "play around", "let's play", "play"), "play"),
                (("think", "thinking pose"), "thinking"),
                (("wake up", "stand up", "stop dancing", "idle"), "idle"),
            ]
            for keywords, act_name in action_map:
                if any(re.search(rf"\b{re.escape(k)}\b", low) for k in keywords):
                    self.character.perform_action(act_name)
                    self.popup.add_user_message(prompt)
                    self.popup.add_assistant_message(f"*{self._config.character_name} performs: **{act_name}**!*")
                    self._save_chat_history()
                    return

        narration_triggers = [
            "narrate", "read aloud", "speak this", "speak out", "read this",
            "speak aloud", "read it to me", "say it out loud", "voice this",
            "speak your answer", "read your answer",
        ]
        self._prompt_requested_narration = any(trigger in low for trigger in narration_triggers)

        story_triggers = [
            "story", "full detail", "detailed", "full story", "write a story",
            "in-depth", "comprehensive", "deep dive", "exhaustive", "full explanation",
        ]
        if any(trigger in low for trigger in story_triggers) and not self.popup.isVisible():
            self.popup.show_active()

        display_text = prompt
        if images and not prompt:
            display_text = "📸 [Captured Screen Snip]"
        elif images:
            display_text = f"📸 [Captured Screen Snip]\n{prompt}"

        self.popup.add_user_message(display_text)
        self.popup.start_assistant_message()
        self.popup.set_streaming(True)
        self.popup.set_status("Thinking...")
        self.character.set_state("thinking")

        thread = QtCore.QThread(self)
        worker = StreamWorker(self._bot, self._bot_lock, prompt, images=images)
        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.token_received.connect(self._on_worker_token)
        worker.tool_started.connect(self._on_worker_tool_start)
        worker.tool_finished.connect(self._on_worker_tool_end)
        worker.error_received.connect(self._on_worker_error)
        worker.finished.connect(self._on_worker_finished)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._on_thread_finished)

        self._worker_thread = thread
        self._worker = worker
        thread.start()

    def stop_streaming(self) -> None:
        if hasattr(self, "_tts_manager"):
            self._tts_manager.stop()
        if self._active_narrate_btn is not None:
            self._reset_narrate_btn(self._active_narrate_btn)
            self._active_narrate_btn = None
        if self._worker is not None:
            self._worker.cancel_event.set()
            self.popup.set_status("Stopping...")
        if self._active_confirm_box is not None:
            self._active_confirm_box.reject()
        with self._pending_events_lock:
            for ev in self._pending_events:
                ev.set()

    def _on_worker_token(self, token: str) -> None:
        self.character.set_state("talking")
        self.popup.set_status("Replying...")
        self.popup.append_assistant_token(token)

    def _on_worker_tool_start(self, name: str, args_txt: str) -> None:
        self.character.set_state("thinking")
        self.popup.set_status(f"Running tool: {name}...")
        self.popup.reset_streaming_preview(f"<i>Checking {html.escape(name)}...</i>")
        self.character.show_speech_bubble(f"Checking {name}...")

    def _on_worker_tool_end(self, name: str, result: str) -> None:
        self.popup.set_status(f"Got {name} result, replying...")

    def _on_worker_error(self, message: str) -> None:
        self.character.set_state("idle")
        self.popup.show_error(message)

    def _on_worker_finished(self, final_text: str) -> None:
        self.popup.set_streaming(False)
        self.popup.finish_assistant_message(final_text)
        self.character.set_state("idle")
        self._save_chat_history()
        if getattr(self._config, "enable_long_term_memory", True):
            current_mems = memory_manager.load_memories()
            with self._bot_lock:
                self._bot.config.system_prompt = build_effective_system_prompt(
                    self._config.character_name,
                    self._config.personality_prompt,
                    self._config.use_tools,
                    enable_system_tools=self._config.enable_system_tools,
                    allow_all_drives=bool(self._config.allow_all_user_folders),
                    memories=current_mems,
                    enable_long_term_memory=True,
                )
        if final_text and not self.popup.isVisible():
            self.character.show_speech_bubble(final_text)
        should_narrate = (
            getattr(self._config, "tts_enabled", True)
            and bool(final_text)
            and (
                self._prompt_requested_narration
                or self._alexa_reply_pending
                or getattr(self._config, "tts_auto_narrate", False)
            )
        )
        self._prompt_requested_narration = False
        if should_narrate and hasattr(self, "_tts_manager"):
            if hasattr(self, "_wake_listener"):
                self._wake_listener.pause()
            self._tts_manager.speak(
                final_text,
                character_id=getattr(self._config, "character_id", "lumi"),
                voice_override=getattr(self._config, "tts_voice", "auto"),
                speed=getattr(self._config, "tts_speed", 1.0),
                on_started=lambda: QtCore.QMetaObject.invokeMethod(
                    self, "_on_narration_started", QtCore.Qt.ConnectionType.QueuedConnection
                ),
                on_finished=lambda: QtCore.QMetaObject.invokeMethod(
                    self, "_on_narration_finished", QtCore.Qt.ConnectionType.QueuedConnection
                ),
            )

    def _on_thread_finished(self) -> None:
        self._worker_thread = None
        self._worker = None

    def _on_narrate_requested(self, text: str, btn: QtWidgets.QPushButton) -> None:
        if not hasattr(self, "_tts_manager"):
            return
        if self._active_narrate_btn is btn and self._tts_manager.is_speaking():
            self._tts_manager.stop()
            self._reset_narrate_btn(btn)
            self._active_narrate_btn = None
            return

        if self._active_narrate_btn is not None and self._active_narrate_btn is not btn:
            self._reset_narrate_btn(self._active_narrate_btn)

        self._active_narrate_btn = btn
        try:
            btn.setText("⏹ Stop")
            btn.setStyleSheet(
                "QPushButton { background: #dc2626; color: #ffffff; border: 1px solid #ef4444; "
                "border-radius: 4px; padding: 2px 8px; font-size: 11px; font-weight: bold; } "
                "QPushButton:hover { background: #b91c1c; }"
            )
        except Exception:
            pass

        def _on_speech_started():
            QtCore.QMetaObject.invokeMethod(
                self, "_on_narration_started", QtCore.Qt.ConnectionType.QueuedConnection
            )

        def _on_speech_finished():
            QtCore.QMetaObject.invokeMethod(
                self, "_on_narration_finished", QtCore.Qt.ConnectionType.QueuedConnection
            )

        self._tts_manager.speak(
            text,
            character_id=getattr(self._config, "character_id", "lumi"),
            voice_override=getattr(self._config, "tts_voice", "auto"),
            speed=getattr(self._config, "tts_speed", 1.0),
            on_started=_on_speech_started,
            on_finished=_on_speech_finished,
        )

    @QtCore.Slot()
    def _on_narration_started(self) -> None:
        self.character.set_state("talking")
        self.popup.set_narration_bar_state(active=True, paused=False)

    @QtCore.Slot()
    def _on_narration_finished(self) -> None:
        self.character.set_state("idle")
        self.popup.set_narration_bar_state(active=False, paused=False)
        if self._active_narrate_btn is not None:
            self._reset_narrate_btn(self._active_narrate_btn)
            self._active_narrate_btn = None
        if self._alexa_reply_pending:
            self._alexa_reply_pending = False
            if (
                getattr(self._config, "alexa_mode_enabled", False)
                and getattr(self._config, "alexa_follow_up_enabled", True)
                and hasattr(self, "_voice_input")
                and not self._voice_input.is_recording()
            ):
                if hasattr(self, "_wake_listener"):
                    self._wake_listener.pause()
                self._alexa_followup_mode = True
                err = self._voice_input.start_recording(
                    silence_timeout=1.6,
                    max_duration=6.5,
                    on_auto_stop=lambda: QtCore.QMetaObject.invokeMethod(
                        self, "_on_mic_auto_stop", QtCore.Qt.ConnectionType.QueuedConnection
                    ),
                )
                if not err:
                    self.popup.set_mic_state("listening")
                    self.popup.set_status("Listening for follow-up...")
                    return
                self._alexa_followup_mode = False
        if getattr(self._config, "alexa_mode_enabled", False) and hasattr(self, "_wake_listener"):
            self._wake_listener.resume()

    def _on_narrate_pause_toggled(self) -> None:
        if not hasattr(self, "_tts_manager") or not self._tts_manager.is_speaking():
            return
        paused = self._tts_manager.toggle_pause()
        self.character.set_state("idle" if paused else "talking")
        self.popup.set_narration_bar_state(active=True, paused=paused)

    def _on_narrate_stop_requested(self) -> None:
        if hasattr(self, "_tts_manager"):
            self._tts_manager.stop()
        self.character.set_state("idle")
        self.popup.set_narration_bar_state(active=False, paused=False)
        if self._active_narrate_btn is not None:
            self._reset_narrate_btn(self._active_narrate_btn)
            self._active_narrate_btn = None

    def _on_narrate_speed_changed(self, speed: float) -> None:
        self._config.tts_speed = float(speed)
        self._config.save()
        if hasattr(self, "_tts_manager"):
            self._tts_manager.set_speed(speed)
        self.popup.show_toast(f"Narration speed: {speed:.2g}x")

    def _on_mic_toggled(self) -> None:
        if not hasattr(self, "_voice_input"):
            return
        if self._voice_input.is_recording():
            self._stop_and_transcribe_mic()
            return

        if hasattr(self, "_tts_manager") and self._tts_manager.is_speaking():
            self._on_narrate_stop_requested()

        if hasattr(self, "_wake_listener") and self._wake_listener.is_running():
            self._wake_listener.pause()

        err = self._voice_input.start_recording(
            on_auto_stop=lambda: QtCore.QMetaObject.invokeMethod(
                self, "_on_mic_auto_stop", QtCore.Qt.ConnectionType.QueuedConnection
            ),
        )
        if err:
            self.popup.show_toast(err)
            if getattr(self._config, "alexa_mode_enabled", False) and hasattr(self, "_wake_listener"):
                self._wake_listener.resume()
            return
        self.popup.set_mic_state("listening")
        self.character.set_state("thinking")

    def toggle_alexa_mode(self, enabled: bool, silent: bool = False) -> None:
        self._config.alexa_mode_enabled = bool(enabled)
        self._config.save()
        if hasattr(self, "popup"):
            self.popup.set_alexa_mode_checked(bool(enabled))
        if not hasattr(self, "_wake_listener"):
            return
        if enabled:
            phrases = voice_input.build_wake_phrases(
                getattr(self._config, "character_name", "Lumi"),
                getattr(self._config, "alexa_wake_word", "auto"),
            )
            err = self._wake_listener.start(
                phrases,
                on_wake=lambda cmd: QtCore.QMetaObject.invokeMethod(
                    self,
                    "_on_wake_word_detected",
                    QtCore.Qt.ConnectionType.QueuedConnection,
                    QtCore.Q_ARG(str, cmd),
                ),
            )
            if err:
                self._config.alexa_mode_enabled = False
                self._config.save()
                self.popup.set_alexa_mode_checked(False)
                if not silent:
                    self.popup.show_toast(err)
                return
            if not silent:
                cname = getattr(self._config, "character_name", "Lumi") or "Lumi"
                self.popup.show_toast(f"Alexa Mode ON — Say 'Hey {cname}' or 'Alexa'")
                self.character.show_speech_bubble(f"🎧 Listening for 'Hey {cname}'!", duration_ms=3500)
        else:
            self._wake_listener.stop()
            self._alexa_reply_pending = False
            self._alexa_followup_mode = False
            if not silent:
                self.popup.show_toast("Alexa Mode OFF")

    @staticmethod
    def _play_wake_chime() -> None:
        if sys.platform != "win32":
            return
        def _beep():
            try:
                import winsound
                winsound.Beep(784, 70)
                winsound.Beep(1046, 100)
            except Exception:
                pass
        threading.Thread(target=_beep, daemon=True).start()

    @QtCore.Slot(str)
    def _on_wake_word_detected(self, inline_command: str) -> None:
        if hasattr(self, "_tts_manager") and self._tts_manager.is_speaking():
            self._on_narrate_stop_requested()
        if hasattr(self, "_wake_listener"):
            self._wake_listener.pause()
        self._play_wake_chime()
        self.character.show()
        self.character.set_state("thinking")

        cmd = (inline_command or "").strip()
        if cmd:
            self._alexa_reply_pending = True
            self.character.show_speech_bubble(f"🎙️ {cmd[:60]}", duration_ms=3000)
            self.send_user_message(cmd)
            return

        self.character.show_speech_bubble("🎙️ Yes? Listening...", duration_ms=4000)
        self._alexa_followup_mode = True
        err = self._voice_input.start_recording(
            silence_timeout=1.8,
            max_duration=30.0,
            on_auto_stop=lambda: QtCore.QMetaObject.invokeMethod(
                self, "_on_mic_auto_stop", QtCore.Qt.ConnectionType.QueuedConnection
            ),
        )
        if err:
            self._alexa_followup_mode = False
            self.popup.show_toast(err)
            if getattr(self._config, "alexa_mode_enabled", False):
                self._wake_listener.resume()
            return
        self.popup.set_mic_state("listening")

    @QtCore.Slot()
    def _on_mic_auto_stop(self) -> None:
        if hasattr(self, "_voice_input") and self._voice_input.is_recording():
            self._stop_and_transcribe_mic()

    def _stop_and_transcribe_mic(self) -> None:
        self.popup.set_mic_state("transcribing")
        lang = getattr(self._config, "voice_input_language", "auto")
        self._voice_input.stop_and_transcribe_async(
            language=lang,
            model_size="small",
            on_done=lambda res: QtCore.QMetaObject.invokeMethod(
                self,
                "_on_transcription_done",
                QtCore.Qt.ConnectionType.QueuedConnection,
                QtCore.Q_ARG(str, res.text),
                QtCore.Q_ARG(str, res.error),
                QtCore.Q_ARG(str, res.language),
            ),
        )

    @QtCore.Slot(str, str, str)
    def _on_transcription_done(self, text: str, error: str, detected_lang: str) -> None:
        self.popup.set_mic_state("idle")
        self.character.set_state("idle")
        was_alexa = bool(getattr(self, "_alexa_followup_mode", False))
        self._alexa_followup_mode = False

        if was_alexa:
            if text:
                self._alexa_reply_pending = True
                self.send_user_message(text)
                return
            if getattr(self._config, "alexa_mode_enabled", False) and hasattr(self, "_wake_listener"):
                self._wake_listener.resume()
            return

        if error and not text:
            self.popup.show_toast(error)
            if getattr(self._config, "alexa_mode_enabled", False) and hasattr(self, "_wake_listener"):
                self._wake_listener.resume()
            return
        if text:
            auto_send = bool(getattr(self._config, "voice_auto_send", False))
            self.popup.insert_transcribed_text(text, auto_send=auto_send)
            if detected_lang and not auto_send:
                self.popup.show_toast(f"Transcribed ({detected_lang}) — Press Enter to send")
        if getattr(self._config, "alexa_mode_enabled", False) and hasattr(self, "_wake_listener"):
            self._wake_listener.resume()

    def _reset_narrate_btn(self, btn: QtWidgets.QPushButton) -> None:
        try:
            btn.setText("🔊 Narrate")
            btn.setStyleSheet(
                "QPushButton { background: rgba(51, 65, 85, 0.6); color: #94a3b8; border: 1px solid rgba(71, 85, 105, 0.4); "
                "border-radius: 4px; padding: 2px 8px; font-size: 11px; font-weight: 500; } "
                "QPushButton:hover { background: rgba(59, 130, 246, 0.35); color: #60a5fa; border-color: #3b82f6; }"
            )
        except Exception:
            pass

    def _on_ticker_score_clicked(self, match_id: str, title: str) -> None:
        self.show_character()
        self._position_popup_near_character()
        self.popup.show()
        self.popup.raise_()
        if match_id and title:
            q = f"Show me live cricket scores and full scorecard for {title} (Match ID: {match_id})"
        elif title:
            q = f"Show me live cricket scores and scorecard for {title}"
        else:
            q = "Show me live cricket scores"
        self.send_user_message(q)

    def _on_ticker_match_selected(self, match_id: str, title: str) -> None:
        self._config.cricket_ticker_match_id = match_id
        self._config.save()
        self._fetch_cricket_ticker_data()

    def _on_ticker_view_all_requested(self) -> None:
        self.show_character()
        self._position_popup_near_character()
        self.popup.show()
        self.popup.raise_()
        self.send_user_message("Show live cricket scores and summary for all active matches")

    def _on_ticker_dismissed(self) -> None:
        self._config.cricket_ticker_enabled = False
        self._config.save()
        if hasattr(self, "_cricket_timer"):
            self._cricket_timer.stop()

    def toggle_cricket_ticker(self, enabled: bool) -> None:
        self._config.cricket_ticker_enabled = enabled
        self._config.save()
        if enabled:
            if hasattr(self, "_cricket_timer") and not self._cricket_timer.isActive():
                self._cricket_timer.start()
            self._show_cricket_ticker()
            self._fetch_cricket_ticker_data()
        else:
            if hasattr(self, "_cricket_timer"):
                self._cricket_timer.stop()
            if hasattr(self, "cricket_ticker"):
                self.cricket_ticker.hide()

    def toggle_voice_replies(self, enabled: bool) -> None:
        self._config.tts_enabled = enabled
        self._config.save()
        if hasattr(self, "popup"):
            self.popup.apply_config(self._config)
        if not enabled and hasattr(self, "_tts_manager"):
            self._tts_manager.stop()

    def _on_popup_voice_toggled(self, enabled: bool) -> None:
        self.toggle_voice_replies(enabled)

    @QtCore.Slot(dict)
    def _on_cricket_ticker_data_ready(self, data: dict) -> None:
        if not getattr(self._config, "cricket_ticker_enabled", True):
            return
        if hasattr(self, "cricket_ticker"):
            self.cricket_ticker.update_data(data)
            if not self.cricket_ticker.isVisible() and self.character.isVisible():
                self._show_cricket_ticker()

    def _fetch_cricket_ticker_data(self) -> None:
        if not getattr(self._config, "cricket_ticker_enabled", True) or not self.character.isVisible():
            return

        pinned_id = getattr(self._config, "cricket_ticker_match_id", "")
        team_filter = getattr(self._config, "cricket_ticker_team_filter", "")

        def _worker():
            try:
                data = api_tools.get_live_cricket_ticker_data(query=team_filter, match_id=pinned_id)
                if data:
                    self._cricket_ticker_data_ready.emit(data)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    @QtCore.Slot()
    def _show_cricket_ticker(self) -> None:
        if not getattr(self._config, "cricket_ticker_enabled", True) or not self.character.isVisible():
            return
        p_geo = self.popup.frameGeometry() if (hasattr(self, "popup") and self.popup.isVisible()) else None
        self.cricket_ticker.reposition_near(self.character.frameGeometry(), popup_geo=p_geo)
        self.cricket_ticker.show()
        self.cricket_ticker.raise_()

    def activate_from_second_launch(self) -> None:
        self.show_character()
        self._position_popup_near_character()
        self.popup.show()
        self.popup.focus_input()

    def quit_app(self) -> None:
        if hasattr(self, "_cricket_timer"):
            self._cricket_timer.stop()
        if hasattr(self, "cricket_ticker"):
            self.cricket_ticker.close()
        if hasattr(self, "_tts_manager"):
            self._tts_manager.stop()
        if hasattr(self, "_wake_listener"):
            self._wake_listener.stop()
        if hasattr(self, "_voice_input"):
            self._voice_input.cancel()
        if self._startup_wake_timer is not None:
            self._startup_wake_timer.stop()
        self.wakeup_bubble._hide_timer.stop()
        self.wakeup_bubble.close()
        self.stop_streaming()
        if self._worker_thread is not None and self._worker_thread.isRunning():
            self._worker_thread.wait(1500)
        if self._briefing_thread is not None and self._briefing_thread.isRunning():
            self._briefing_thread.quit()
            self._briefing_thread.wait(1500)
        if self._instance_guard is not None:
            self._instance_guard.close()
        self._hotkey_filter.unregister()
        self._tray.hide()
        self._app.quit()


# ============================================================
# LAUNCHER
# ============================================================

def launch_desktop_companion(
    provider: Optional[str] = None,
    model: Optional[str] = None,
    sprite: Optional[str] = None,
    name: Optional[str] = None,
    single_instance: bool = True,
    instance_name: str = SINGLE_INSTANCE_NAME,
    startup: bool = False,
) -> int:
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Desktop AI Character")

    if single_instance and notify_running_instance(instance_name):
        return 0

    cfg = CharacterConfig.load()
    if provider:
        cfg.provider = provider
        if not model:
            cfg.model_name = chatbot.default_model_for_provider(provider)
    if model:
        cfg.model_name = model
    if sprite:
        cfg.sprite_path = sprite
    if name:
        cfg.character_name = name

    ico_path = chatbot.get_bundle_dir() / "assets" / "app_icon.ico"
    if not cfg.sprite_path and ico_path.is_file():
        app.setWindowIcon(QtGui.QIcon(str(ico_path)))
    else:
        app.setWindowIcon(QtGui.QIcon(draw_pet_pixmap(64, cfg.sprite_path, cfg.character_id)))

    controller = DesktopCompanionApp(app, cfg)
    if single_instance:
        guard = SingleInstanceGuard(instance_name)
        if guard.start_listening():
            guard.activated.connect(controller.activate_from_second_launch)
            controller._instance_guard = guard
    controller.start(startup_launch=startup)
    return app.exec()


def main() -> None:
    # Windowed PyInstaller .exe launches with sys.stdout / sys.stderr as None
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    try:
        import faulthandler
        crash_log_path = chatbot.get_app_dir() / "companion_crash.log"
        _crash_fp = open(crash_log_path, "a", encoding="utf-8")
        faulthandler.enable(file=_crash_fp, all_threads=True)
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="Always-On-Screen Desktop AI Character Companion")
    parser.add_argument("--provider", choices=list(chatbot.PROVIDER_SPECS.keys()), default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--sprite", default=None, help="Path to custom PNG/GIF/WebP character image")
    parser.add_argument("--name", default=None, help="Custom character name")
    parser.add_argument("--multi", action="store_true", help="Allow running alongside an existing instance")
    parser.add_argument("--startup", action="store_true", help="Launched at Windows Startup with gentle wake-up greeting")
    parser.add_argument("--instance-name", default=SINGLE_INSTANCE_NAME, help=argparse.SUPPRESS)
    args = parser.parse_args()

    raise SystemExit(
        launch_desktop_companion(
            provider=args.provider,
            model=args.model,
            sprite=args.sprite,
            name=args.name,
            single_instance=not args.multi,
            instance_name=args.instance_name,
            startup=args.startup,
        )
    )


if __name__ == "__main__":
    main()
