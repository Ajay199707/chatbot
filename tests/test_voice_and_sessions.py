import json
from pathlib import Path

import numpy as np

import chat_sessions
import desktop_companion
import voice_input


def test_chat_session_manager_crud_and_migration(tmp_path: Path):
    legacy = tmp_path / "chat_history.json"
    legacy.write_text(
        json.dumps([
            {"role": "user", "content": "Tell me a detailed Tamil story about space"},
            {"role": "assistant", "content": "Once upon a time in Chennai..."},
        ]),
        encoding="utf-8",
    )

    mgr = chat_sessions.ChatSessionManager(tmp_path / "sessions", legacy_history_file=legacy)
    sessions = mgr.list_sessions()
    assert len(sessions) == 1
    assert "Tell me a detailed Tamil story" in sessions[0].title
    assert sessions[0].message_count == 2

    # Create second session
    s2 = mgr.create_session("Coding Help")
    assert mgr.get_active_session_id() == s2.id
    mgr.save_messages(s2.id, [{"role": "user", "content": "How to use pytest?"}], auto_title=False)
    assert len(mgr.list_sessions()) == 2
    assert len(mgr.list_sessions(query="coding")) == 1
    assert len(mgr.list_sessions(query="tamil")) == 1

    # Rename
    assert mgr.rename_session(s2.id, "Pytest Notes")
    assert mgr.get_session(s2.id).title == "Pytest Notes"

    # Delete
    new_active = mgr.delete_session(s2.id)
    assert new_active == sessions[0].id
    assert len(mgr.list_sessions()) == 1


def test_tts_manager_speed_and_pause_state():
    tts = desktop_companion.TextToSpeechManager()
    assert tts.is_speaking() is False
    assert tts.is_paused() is False

    tts.set_speed(1.25)
    assert tts.get_speed() == 1.25
    assert tts._format_speed_rate(1.25) == "+25%"
    assert tts._format_speed_rate(0.85) == "-15%"
    assert tts._format_speed_rate(1.0, base_rate="+5%") == "+5%"

    # Clamping
    tts.set_speed(5.0)
    assert tts.get_speed() == 2.0
    tts.set_speed(0.1)
    assert tts.get_speed() == 0.5


def test_voice_input_short_or_silent_audio():
    transcriber = voice_input.WhisperTranscriber(model_size="tiny")
    short = np.zeros((100,), dtype=np.int16)
    res_short = transcriber.transcribe_pcm16(short)
    assert res_short.text == ""
    assert "short" in res_short.error.lower()

    silent = np.zeros((16000,), dtype=np.int16)
    res_silent = transcriber.transcribe_pcm16(silent)
    assert res_silent.text == ""
    assert "no speech" in res_silent.error.lower()


def test_popup_has_mic_narration_bar_and_sessions_drawer():
    from PySide6 import QtWidgets
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    cfg = desktop_companion.CharacterConfig()
    popup = desktop_companion.ChatPopupWindow(cfg)

    assert hasattr(popup, "_mic_btn")
    assert hasattr(popup, "_narration_bar")
    assert hasattr(popup, "_sessions_drawer")

    popup.set_narration_bar_state(active=True, paused=False)
    assert popup._narration_bar.isHidden() is False
    assert "Pause" in popup._narr_pause_btn.text()

    popup.set_narration_bar_state(active=True, paused=True)
    assert "Resume" in popup._narr_pause_btn.text()

    popup.set_narration_bar_state(active=False, paused=False)
    assert popup._narration_bar.isHidden() is True

    popup.set_mic_state("listening")
    assert popup._mic_btn.text() == "⏹"
    popup.set_mic_state("idle")
    assert popup._mic_btn.text() == "🎙️"
    popup.insert_transcribed_text("Hello Lumi", auto_send=False)
    assert popup._input.toPlainText() == "Hello Lumi"

    assert hasattr(popup, "_alexa_btn")
    popup.set_alexa_mode_checked(True)
    assert popup._alexa_btn.isChecked() is True
    assert popup._alexa_btn.text() == "🟢"
    popup.set_alexa_mode_checked(False)
    assert popup._alexa_btn.isChecked() is False
    assert popup._alexa_btn.text() == "🎧"


def test_wake_word_matching_and_inline_command():
    phrases = voice_input.build_wake_phrases("Lumi", "auto")
    matched, cmd = voice_input.extract_wake_command("Hey Lumi, what is the weather today?", phrases)
    assert matched is True
    assert cmd == "what is the weather today?"

    matched2, cmd2 = voice_input.extract_wake_command("Hey Lumi", phrases)
    assert matched2 is True
    assert cmd2 == ""

    matched3, cmd3 = voice_input.extract_wake_command("Alexa set a timer for 5 minutes", phrases)
    assert matched3 is True
    assert cmd3 == "set a timer for 5 minutes"

    matched4, _ = voice_input.extract_wake_command("Good morning everyone", phrases)
    assert matched4 is False


def test_system_media_control_validation():
    import system_tools
    res_bad = system_tools.media_control("invalid_action")
    assert "Unknown media action" in res_bad
    assert "media_control" in system_tools.SYSTEM_TOOL_FUNCTIONS
