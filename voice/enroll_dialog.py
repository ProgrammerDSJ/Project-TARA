"""Interactive 15-second local Voiceprint Enrollment & Live Verification dialog."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from voice.audio_cleaner import AudioCleaner
from voice.mic_stream import SAMPLE_RATE, MicStream
from voice.voiceprint import DEFAULT_THRESHOLD, ENROLLMENT_PHRASES, VoiceprintManager

if TYPE_CHECKING:
    import numpy as np


class VoiceEnrollDialog(QDialog):
    """Guides the user through 3 short phrases to save ~/.tara/voiceprint.npy + live self-test."""

    level_ready = Signal(float)
    enroll_done = Signal(dict)
    enroll_failed = Signal(str)
    verify_done = Signal(object, float)  # (bool | None, score)
    status_note = Signal(str)

    def __init__(
        self,
        voiceprint: VoiceprintManager | None = None,
        cleaner: AudioCleaner | None = None,
        threshold: float = DEFAULT_THRESHOLD,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.voiceprint = voiceprint or VoiceprintManager()
        self.cleaner = cleaner or AudioCleaner(enable_neural=True)
        self._threshold = float(threshold)

        self._step_idx = 0
        self._samples: list[Any] = []
        self._mic: MicStream | None = None
        self._recording = False
        self._testing = False
        self._elapsed_ms = 0

        self.setWindowTitle("Project TARA — Voiceprint Enrollment")
        self.setMinimumWidth(500)
        self.setStyleSheet(
            "QDialog { background-color: #141414; color: #E4E4E7; "
            "font-family: 'Segoe UI Variable', 'Segoe UI', sans-serif; }"
            "QLabel { color: #D4D4D8; font-size: 13px; }"
            "QFrame#PhraseCard { background-color: #1C1C1F; border: 1px solid #2E2E34; border-radius: 12px; }"
            "QProgressBar { background-color: #1C1C1F; border: 1px solid #2E2E34; border-radius: 5px; height: 8px; }"
            "QProgressBar::chunk { background-color: #F3B082; border-radius: 4px; }"
            "QPushButton { background-color: #242429; color: #F4F4F5; "
            "border: 1px solid #35353C; border-radius: 8px; padding: 7px 14px; font-size: 12px; font-weight: 500; }"
            "QPushButton:hover { background-color: #2E2E35; }"
            "QPushButton:disabled { color: #71717A; background-color: #1A1A1D; }"
            "QPushButton#PrimaryBtn { background-color: #F3B082; color: #141414; border: none; font-weight: 600; }"
            "QPushButton#PrimaryBtn:hover { background-color: #F7C29E; }"
            "QPushButton#DangerBtn { background-color: rgba(239, 68, 68, 40); color: #FCA5A5; "
            "border: 1px solid rgba(248, 113, 113, 120); }"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        title = QLabel("✦ Enroll Your Voiceprint")
        title.setStyleSheet("color: #F4F4F5; font-size: 16px; font-weight: 600;")
        root.addWidget(title)

        sub = QLabel(
            "Read 3 short phrases naturally. Your voiceprint is stored locally at ~/.tara/voiceprint.npy "
            "so TARA transcribes only your voice and ignores TV or background speakers."
        )
        sub.setWordWrap(True)
        sub.setStyleSheet("color: #A1A1AA; font-size: 12px;")
        root.addWidget(sub)

        self.step_lbl = QLabel("")
        self.step_lbl.setStyleSheet("color: #F3B082; font-size: 12px; font-weight: 600;")
        root.addWidget(self.step_lbl)

        card = QFrame()
        card.setObjectName("PhraseCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 14, 16, 14)
        cl.setSpacing(10)

        self.phrase_lbl = QLabel("")
        self.phrase_lbl.setWordWrap(True)
        self.phrase_lbl.setStyleSheet("color: #FAFAFA; font-size: 14px; line-height: 1.5;")
        cl.addWidget(self.phrase_lbl)

        self.level_bar = QProgressBar()
        self.level_bar.setRange(0, 100)
        self.level_bar.setValue(0)
        self.level_bar.setTextVisible(False)
        cl.addWidget(self.level_bar)
        root.addWidget(card)

        self.feedback_lbl = QLabel("")
        self.feedback_lbl.setWordWrap(True)
        self.feedback_lbl.setStyleSheet("color: #A1A1AA; font-size: 12px;")
        root.addWidget(self.feedback_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.record_btn = QPushButton("● Record Phrase 1")
        self.record_btn.setObjectName("PrimaryBtn")
        self.record_btn.setCursor(Qt.PointingHandCursor)
        self.record_btn.clicked.connect(self._toggle_record)
        btn_row.addWidget(self.record_btn)

        self.test_btn = QPushButton("Test My Voice (3s)")
        self.test_btn.setCursor(Qt.PointingHandCursor)
        self.test_btn.setEnabled(self.voiceprint.is_enrolled())
        self.test_btn.clicked.connect(self._start_live_test)
        btn_row.addWidget(self.test_btn)

        self.reset_btn = QPushButton("Start Over")
        self.reset_btn.setCursor(Qt.PointingHandCursor)
        self.reset_btn.clicked.connect(self._reset_flow)
        btn_row.addWidget(self.reset_btn)

        btn_row.addStretch(1)

        self.close_btn = QPushButton("Done")
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.clicked.connect(self.accept)
        btn_row.addWidget(self.close_btn)
        root.addLayout(btn_row)

        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._on_tick)

        self.level_ready.connect(self._update_level)
        self.enroll_done.connect(self._on_enroll_done)
        self.enroll_failed.connect(self._on_enroll_failed)
        self.verify_done.connect(self._on_verify_done)
        self.status_note.connect(self._set_feedback_muted)

        self._refresh_prompt()
        if self.voiceprint.is_enrolled():
            meta = self.voiceprint.get_metadata()
            cons = meta.get("self_consistency")
            extra = f" (consistency: {int(cons * 100)}%)" if isinstance(cons, (int, float)) else ""
            self._set_feedback_ok(
                f"✓ Existing voiceprint found{extra}. Record 3 phrases to re-enroll, or click 'Test My Voice (3s)'."
            )

    def _refresh_prompt(self) -> None:
        total = len(ENROLLMENT_PHRASES)
        if self._step_idx < total:
            self.step_lbl.setText(f"Phrase {self._step_idx + 1} of {total}")
            self.phrase_lbl.setText(f'“{ENROLLMENT_PHRASES[self._step_idx]}”')
            self.record_btn.setText(f"● Record Phrase {self._step_idx + 1}")
            self.record_btn.setObjectName("PrimaryBtn")
            self.record_btn.setEnabled(True)
        else:
            self.step_lbl.setText(f"All {total} phrases recorded")
            self.phrase_lbl.setText("Processing your local voiceprint…")
            self.record_btn.setEnabled(False)
        self.record_btn.style().unpolish(self.record_btn)
        self.record_btn.style().polish(self.record_btn)

    def _set_feedback_muted(self, text: str) -> None:
        self.feedback_lbl.setStyleSheet("color: #A1A1AA; font-size: 12px;")
        self.feedback_lbl.setText(text)

    def _set_feedback_ok(self, text: str) -> None:
        self.feedback_lbl.setStyleSheet("color: #4ADE80; font-size: 12px; font-weight: 500;")
        self.feedback_lbl.setText(text)

    def _set_feedback_err(self, text: str) -> None:
        self.feedback_lbl.setStyleSheet("color: #F87171; font-size: 12px; font-weight: 500;")
        self.feedback_lbl.setText(text)

    def _update_level(self, level: float) -> None:
        self.level_bar.setValue(int(max(0.0, min(1.0, level)) * 100))

    def _toggle_record(self) -> None:
        if self._testing:
            return
        if not self._recording:
            self._start_phrase_recording()
        else:
            self._finish_phrase_recording()

    def _start_phrase_recording(self) -> None:
        try:
            self._mic = MicStream(on_level=self.level_ready.emit)
            self._mic.start()
        except Exception as exc:
            self._set_feedback_err(f"Could not open microphone: {exc}")
            return

        self._recording = True
        self._elapsed_ms = 0
        self.record_btn.setText("■ Stop & Save Phrase (0.0s)")
        self.record_btn.setObjectName("DangerBtn")
        self.record_btn.style().unpolish(self.record_btn)
        self.record_btn.style().polish(self.record_btn)
        self.test_btn.setEnabled(False)
        self._set_feedback_muted("Speak naturally now, then click Stop (auto-stops at 7s)…")
        self._timer.start()

    def _on_tick(self) -> None:
        self._elapsed_ms += 100
        secs = self._elapsed_ms / 1000.0
        if self._recording:
            self.record_btn.setText(f"■ Stop & Save Phrase ({secs:.1f}s)")
            if self._elapsed_ms >= 7000:
                self._finish_phrase_recording()
        elif self._testing:
            rem = max(0.0, 3.0 - secs)
            self.test_btn.setText(f"Listening… {rem:.1f}s")
            if self._elapsed_ms >= 3000:
                self._finish_live_test()

    def _finish_phrase_recording(self) -> None:
        self._timer.stop()
        self._recording = False
        audio = self._mic.stop() if self._mic else None
        self._mic = None
        self.level_bar.setValue(0)

        if audio is None or len(audio) < int(SAMPLE_RATE * 0.8):
            self._set_feedback_err("Recording was too short (< 0.8s). Please read the full phrase and try again.")
            self._refresh_prompt()
            return

        self._samples.append(audio)
        self._step_idx += 1
        self._refresh_prompt()

        if self._step_idx >= len(ENROLLMENT_PHRASES):
            self._run_enrollment_bg()
        else:
            self._set_feedback_ok(
                f"✓ Phrase {self._step_idx} captured ({len(audio) / SAMPLE_RATE:.1f}s). Ready for the next phrase!"
            )

    def _run_enrollment_bg(self) -> None:
        self.record_btn.setEnabled(False)
        self.test_btn.setEnabled(False)
        self._set_feedback_muted("Computing your local WeSpeaker voiceprint (first run downloads ~25 MB)…")
        samples = list(self._samples)

        def _worker() -> None:
            try:
                self.status_note.emit("Cleaning voice samples…")
                self.cleaner.ensure_loaded()
                cleaned = [self.cleaner.clean(s) for s in samples]
                self.status_note.emit("Extracting speaker embeddings…")
                res = self.voiceprint.enroll_samples(cleaned, sample_rate=SAMPLE_RATE)
                self.enroll_done.emit(res)
            except Exception as exc:
                self.enroll_failed.emit(str(exc))

        threading.Thread(target=_worker, name="TaraVoiceEnroll", daemon=True).start()

    def _on_enroll_done(self, res: dict) -> None:
        cons = int(float(res.get("self_consistency", 0.0)) * 100)
        used = res.get("samples_used", 0)
        self.step_lbl.setText("✓ Voiceprint Active")
        self.phrase_lbl.setText(
            f"Saved locally ({used} samples, consistency {cons}%). "
            "Click 'Test My Voice (3s)' below to test your voice vs. background audio!"
        )
        self._set_feedback_ok(f"✓ Voiceprint enrolled at {res.get('path')}")
        self.test_btn.setEnabled(True)
        self.record_btn.setEnabled(False)

    def _on_enroll_failed(self, err: str) -> None:
        self._set_feedback_err(f"Enrollment failed: {err}")
        self._reset_flow()

    def _start_live_test(self) -> None:
        if self._recording or self._testing:
            return
        try:
            self._mic = MicStream(on_level=self.level_ready.emit)
            self._mic.start()
        except Exception as exc:
            self._set_feedback_err(f"Could not open microphone: {exc}")
            return

        self._testing = True
        self._elapsed_ms = 0
        self.record_btn.setEnabled(False)
        self.test_btn.setEnabled(False)
        self._set_feedback_muted("Speak for 3 seconds (or play someone else's voice to test rejection)…")
        self._timer.start()

    def _finish_live_test(self) -> None:
        self._timer.stop()
        self._testing = False
        audio = self._mic.stop() if self._mic else None
        self._mic = None
        self.level_bar.setValue(0)
        self.test_btn.setText("Checking…")

        def _worker() -> None:
            try:
                if audio is None or len(audio) < 3200:
                    self.verify_done.emit(None, 0.0)
                    return
                proc = self.cleaner.clean(audio)
                is_owner, score = self.voiceprint.verify(
                    proc, threshold=self._threshold, min_voiced_sec=0.45
                )
                self.verify_done.emit(is_owner, score)
            except Exception:
                self.verify_done.emit(None, 0.0)

        threading.Thread(target=_worker, name="TaraVoiceVerifyTest", daemon=True).start()

    def _on_verify_done(self, is_owner: object, score: float) -> None:
        self.test_btn.setText("Test My Voice (3s)")
        self.test_btn.setEnabled(self.voiceprint.is_enrolled())
        if self._step_idx < len(ENROLLMENT_PHRASES):
            self.record_btn.setEnabled(True)

        if is_owner is True:
            self._set_feedback_ok(
                f"✓ Matched YOUR voice! (similarity: {score:.2f} ≥ threshold {self._threshold:.2f})"
            )
        elif is_owner is False:
            self._set_feedback_err(
                f"✕ Blocked as non-owner / background (similarity: {score:.2f} < threshold {self._threshold:.2f})"
            )
        else:
            self._set_feedback_muted("No clear speech detected in the 3-second test clip. Try speaking a bit louder.")

    def _reset_flow(self) -> None:
        self._stop_mic_safe()
        self._step_idx = 0
        self._samples.clear()
        self._refresh_prompt()
        self.test_btn.setEnabled(self.voiceprint.is_enrolled())
        self._set_feedback_muted("Ready to record 3 fresh phrases.")

    def _stop_mic_safe(self) -> None:
        self._timer.stop()
        self._recording = False
        self._testing = False
        if self._mic is not None:
            try:
                self._mic.stop()
            except Exception:
                pass
            self._mic = None
        self.level_bar.setValue(0)

    def closeEvent(self, event) -> None:
        self._stop_mic_safe()
        super().closeEvent(event)
