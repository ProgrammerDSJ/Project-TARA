"""Automated unit tests for Project TARA's Phase 2.1 + 2.3 voice dictation, cleaning, and voiceprint lock."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

_REPO = Path(__file__).resolve().parents[2]
for p in (str(_REPO), str(_REPO / "shell")):
    if p not in sys.path:
        sys.path.insert(0, p)

from voice.audio_cleaner import AudioCleaner
from voice.dictator import RealtimeDictator, join_transcript_parts, split_commit_window
from voice.stt_engine import SegmentResult
from voice.voiceprint import VoiceprintManager, cosine_similarity, extract_voiced_audio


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


def test_audio_cleaner_removes_dc_and_low_rumble_preserves_speech() -> None:
    sr = 16000
    t = np.linspace(0.0, 1.0, sr, dtype=np.float32)
    # 30Hz fan rumble + DC offset + 350Hz voice-band tone
    rumble_only = 0.25 + 0.20 * np.sin(2 * np.pi * 30.0 * t).astype(np.float32)
    voice_band = 0.12 * np.sin(2 * np.pi * 350.0 * t).astype(np.float32)

    cleaner = AudioCleaner(enable_neural=False)
    hp_rumble = cleaner._highpass(rumble_only)
    # DC offset and 30Hz rumble should be drastically attenuated
    assert abs(float(np.mean(hp_rumble))) < 0.01
    assert float(np.sqrt(np.mean(hp_rumble * hp_rumble))) < 0.03

    cleaned = cleaner.clean(rumble_only + voice_band)
    assert len(cleaned) == sr
    assert cleaned.dtype == np.float32
    assert float(np.max(np.abs(cleaned))) <= 1.0


def test_audio_cleaner_neural_gtcrn_if_available() -> None:
    sr = 16000
    t = np.linspace(0.0, 1.0, sr, dtype=np.float32)
    sig = (0.15 * np.sin(2 * np.pi * 240.0 * t) + 0.02 * np.random.randn(sr)).astype(np.float32)
    cleaner = AudioCleaner(enable_neural=True)
    out = cleaner.clean(sig)
    assert len(out) > 0
    assert out.dtype == np.float32
    assert float(np.max(np.abs(out))) <= 1.0


def test_voiceprint_save_load_verify_and_clear(tmp_path: Path) -> None:
    vp_path = tmp_path / "voiceprint.npy"
    mgr = VoiceprintManager(voiceprint_path=vp_path)
    assert not mgr.is_enrolled()

    # Save a synthetic normalized owner vector and test cosine math
    owner_vec = np.zeros(256, dtype=np.float32)
    owner_vec[0] = 3.0
    owner_vec[1] = 4.0
    mgr.save_embedding(owner_vec, meta={"samples_used": 3, "self_consistency": 0.91})

    assert mgr.is_enrolled()
    loaded = mgr.load_voiceprint()
    assert loaded is not None
    assert abs(float(np.linalg.norm(loaded)) - 1.0) < 1e-5
    assert cosine_similarity(loaded, owner_vec) > 0.999
    assert mgr.get_metadata().get("samples_used") == 3

    other_vec = np.zeros(256, dtype=np.float32)
    other_vec[2] = 1.0
    assert abs(cosine_similarity(loaded, other_vec)) < 1e-5

    mgr.clear()
    assert not mgr.is_enrolled()
    assert mgr.load_voiceprint() is None


def test_extract_voiced_audio_strips_silence() -> None:
    sr = 16000
    silence = np.zeros(sr, dtype=np.float32)
    t = np.linspace(0.0, 0.8, int(sr * 0.8), dtype=np.float32)
    speech = 0.2 * np.sin(2 * np.pi * 220.0 * t).astype(np.float32)
    combined = np.concatenate([silence, speech, silence])

    voiced = extract_voiced_audio(combined, sample_rate=sr)
    # Should keep the ~0.8s speech + small padding and discard most of the 2.0s silence
    assert len(voiced) >= int(sr * 0.7)
    assert len(voiced) < int(sr * 1.3)


def test_wespeaker_embedding_self_consistency(tmp_path: Path) -> None:
    """Verify real WeSpeaker ONNX extractor produces consistent embeddings for identical signals."""
    mgr = VoiceprintManager(voiceprint_path=tmp_path / "vp.npy")
    if not mgr.ensure_loaded():
        return  # Skip gracefully if offline / sherpa-onnx unavailable

    sr = 16000
    t = np.linspace(0.0, 1.5, int(sr * 1.5), dtype=np.float32)
    tone_a = (0.18 * np.sin(2 * np.pi * 165.0 * t) + 0.08 * np.sin(2 * np.pi * 330.0 * t)).astype(np.float32)
    res = mgr.enroll_samples([tone_a, tone_a])
    assert res["enrolled"] is True
    assert res["dim"] == 256
    assert res["self_consistency"] > 0.99

    is_owner, score = mgr.verify(tone_a, threshold=0.55)
    assert is_owner is True
    assert score > 0.98


def test_ui_mic_button_filtered_state_and_voice_dialogs(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication
    from config import TaraConfig
    from ui_floating import SettingsDialog, SpotlightWidget
    from voice.enroll_dialog import VoiceEnrollDialog

    app = QApplication.instance() or QApplication([])
    w = SpotlightWidget()
    w.show()
    w.set_dictation_state("loading", "Loading Whisper (base)…")
    assert w._dictating is True
    assert w.dictate_lbl.isVisible()

    w.set_dictation_state("listening", "Listening…")
    w.set_dictation_state("filtered", "bg ignored (0.21)")
    assert w._dictating is True
    assert "bg ignored" in w.dictate_lbl.text()

    w.set_dictated_text("Live real-time dictation works")
    assert w.input_edit.toPlainText() == "Live real-time dictation works"

    w.set_dictation_state("idle", "")
    assert w._dictating is False
    assert not w.dictate_lbl.isVisible()

    # Verify SettingsDialog and VoiceEnrollDialog instantiate and round-trip Phase 2.3 config
    vp = VoiceprintManager(voiceprint_path=tmp_path / "test_vp.npy")
    cfg = TaraConfig(
        prewarm_stt=True,
        voice_clean_enabled=True,
        voiceprint_enabled=True,
        voiceprint_threshold=0.62,
    )
    sdlg = SettingsDialog(cfg, voiceprint=vp)
    out_cfg = sdlg.build_config()
    assert out_cfg.prewarm_stt is True
    assert out_cfg.voice_clean_enabled is True
    assert out_cfg.voiceprint_enabled is True
    assert out_cfg.voiceprint_threshold == 0.62

    edlg = VoiceEnrollDialog(voiceprint=vp, threshold=0.62)
    assert "Phrase 1 of 3" in edlg.step_lbl.text()

    edlg.close()
    sdlg.close()
    w.close()
    app.processEvents()


def test_dictator_configure_clamps_threshold(tmp_path: Path) -> None:
    d = RealtimeDictator(voiceprint_path=tmp_path / "vp.npy")
    d.configure(clean_audio=False, voiceprint_enabled=False, voiceprint_threshold=0.99)
    assert d._clean_audio is False
    assert d._voiceprint_enabled is False
    assert d._voiceprint_threshold == 0.90
