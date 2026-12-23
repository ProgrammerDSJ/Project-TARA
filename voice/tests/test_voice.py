"""Automated unit tests for Project TARA's Phase 2.1 real-time dictation logic."""

from __future__ import annotations

import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
for p in (str(_REPO), str(_REPO / "shell")):
    if p not in sys.path:
        sys.path.insert(0, p)

from voice.dictator import join_transcript_parts, split_commit_window
from voice.stt_engine import SegmentResult


def test_join_transcript_parts() -> None:
    assert join_transcript_parts("Hello", "world") == "Hello world"
    assert join_transcript_parts("", "testing") == "testing"
    assert join_transcript_parts("already here", "") == "already here"


def test_rolling_commit_window_keeps_short_audio_live() -> None:
    segs = [
        SegmentResult(0.0, 2.5, "Hey TARA"),
        SegmentResult(2.5, 5.0, "open my notes"),
    ]
    committed, live, drop = split_commit_window(segs, buffer_duration_sec=5.5)
    assert committed == ""
    assert live == "Hey TARA open my notes"
    assert drop == 0.0


def test_rolling_commit_window_commits_old_segments_for_long_speech() -> None:
    segs = [
        SegmentResult(0.0, 6.0, "First long sentence."),
        SegmentResult(6.0, 12.0, "Second long sentence."),
        SegmentResult(12.0, 17.0, "Third sentence near tail."),
        SegmentResult(17.0, 20.0, "Still speaking now"),
    ]
    committed, live, drop = split_commit_window(
        segs, buffer_duration_sec=20.0, max_window_sec=18.0, keep_tail_sec=4.0
    )
    assert committed == "First long sentence. Second long sentence."
    assert live == "Third sentence near tail. Still speaking now"
    assert drop == 12.0


def test_ui_mic_button_and_live_dictation_updates() -> None:
    from PySide6.QtWidgets import QApplication
    from ui_floating import SpotlightWidget

    app = QApplication.instance() or QApplication([])
    w = SpotlightWidget()
    w.show()
    w.set_dictation_state("loading", "Loading Whisper (base)…")
    assert w._dictating is True
    assert w.dictate_lbl.isVisible()

    w.set_dictation_state("listening", "Listening…")
    w.set_dictated_text("Live real-time dictation works")
    assert w.input_edit.toPlainText() == "Live real-time dictation works"

    w.set_dictation_state("idle", "")
    assert w._dictating is False
    assert not w.dictate_lbl.isVisible()
    w.close()
    app.processEvents()
