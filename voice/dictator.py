"""Real-time manual-toggle voice dictator with rolling long-speech commit window."""

from __future__ import annotations

import threading
import time
from typing import Callable

from PySide6.QtCore import QObject, Signal

from voice.mic_stream import SAMPLE_RATE, MicStream
from voice.stt_engine import LocalSTTEngine, SegmentResult


def join_transcript_parts(committed: str, live: str) -> str:
    c = committed.strip()
    l = live.strip()
    if c and l:
        return f"{c} {l}"
    return c or l


def split_commit_window(
    segments: list[SegmentResult],
    buffer_duration_sec: float,
    *,
    max_window_sec: float = 18.0,
    keep_tail_sec: float = 4.0,
) -> tuple[str, str, float]:
    """Split segments into (newly_committed_text, remaining_live_text, drop_seconds).

    When the uncommitted audio buffer exceeds `max_window_sec`, all segments that finished
    before `buffer_duration_sec - keep_tail_sec` are committed and their audio is trimmed,
    keeping real-time transcription latency constant even during multi-minute dictation.
    """
    if not segments:
        return "", "", 0.0

    if buffer_duration_sec < max_window_sec:
        live = " ".join(s.text for s in segments if s.text).strip()
        return "", live, 0.0

    cutoff = max(0.0, buffer_duration_sec - keep_tail_sec)
    committed_segs = [s for s in segments if s.end <= cutoff]
    remaining_segs = [s for s in segments if s.end > cutoff]

    if not committed_segs:
        live = " ".join(s.text for s in segments if s.text).strip()
        return "", live, 0.0

    committed_text = " ".join(s.text for s in committed_segs if s.text).strip()
    live_text = " ".join(s.text for s in remaining_segs if s.text).strip()
    drop_sec = committed_segs[-1].end
    return committed_text, live_text, drop_sec


class RealtimeDictator(QObject):
    """Manual start/stop live voice dictation controller emitting real-time transcripts."""

    state_changed = Signal(str, str)    # ('idle'|'loading'|'listening'|'finalizing'|'error', label)
    transcript_updated = Signal(str)    # full live transcript so far (prefix + committed + live)
    final_ready = Signal(str)           # final complete transcript when user stops mic
    level_changed = Signal(float)       # 0.0..1.0 mic amplitude
    error_occurred = Signal(str)

    def __init__(
        self,
        *,
        model_size: str = "large-v3-turbo",
        poll_interval_sec: float = 1.2,
        min_speech_rms: float = 0.008,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._stt = LocalSTTEngine(model_size=model_size)
        self._poll_interval = poll_interval_sec
        self._min_speech_rms = min_speech_rms
        self._mic: MicStream | None = None
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._active = False
        self._prefix_text = ""
        self._committed_text = ""
        self._last_emitted = ""

    @property
    def is_listening(self) -> bool:
        return self._active

    def set_model_size(self, model_size: str) -> None:
        self._stt.configure(model_size)

    def start(self, existing_text: str = "") -> None:
        """Start manual live dictation; appends cleanly after `existing_text`."""
        if self._active:
            return
        self._prefix_text = existing_text.strip()
        self._committed_text = ""
        self._last_emitted = ""
        self._stop_event.clear()
        self._active = True

        self._worker = threading.Thread(
            target=self._run_session,
            name="TaraRealtimeDictation",
            daemon=True,
        )
        self._worker.start()

    def stop(self) -> None:
        """Stop listening and trigger one final high-accuracy pass on remaining audio."""
        if not self._active:
            return
        self._stop_event.set()

    def _emit_combined(self, live_part: str, *, final: bool = False) -> str:
        body = join_transcript_parts(self._committed_text, live_part)
        full = join_transcript_parts(self._prefix_text, body)
        if final:
            self.final_ready.emit(full)
        elif full != self._last_emitted:
            self._last_emitted = full
            self.transcript_updated.emit(full)
        return full

    def _run_session(self) -> None:
        try:
            # Verify dependencies are installed cleanly
            try:
                import sounddevice  # noqa: F401
                import faster_whisper  # noqa: F401
            except ImportError as exc:
                self._active = False
                self.state_changed.emit("error", "Voice deps missing")
                self.error_occurred.emit(
                    f"Voice dictation dependencies are not installed yet ({exc.name}).\n\n"
                    "Re-run `install.bat` (or `pip install -r requirements.txt`) inside your Project TARA directory."
                )
                return

            self.state_changed.emit("loading", f"Loading Whisper ({self._stt.model_size})…")
            self._stt.ensure_loaded()

            self._mic = MicStream(on_level=self.level_changed.emit)
            self._mic.start()
            self.state_changed.emit("listening", "Listening…")

            while not self._stop_event.wait(self._poll_interval):
                audio = self._mic.snapshot()
                dur = len(audio) / float(SAMPLE_RATE)
                if dur < 0.45:
                    continue

                # Skip pure quiet room noise so Whisper never hallucinates during silent pauses
                import numpy as np
                rms = float(np.sqrt(np.mean(audio * audio))) if len(audio) else 0.0
                if rms < self._min_speech_rms:
                    continue

                prompt_hint = join_transcript_parts(self._prefix_text, self._committed_text)
                segs = self._stt.transcribe_array(audio, initial_prompt=prompt_hint, beam_size=1)
                newly_committed, live_text, drop_sec = split_commit_window(segs, dur)

                if newly_committed and drop_sec > 0.0:
                    self._committed_text = join_transcript_parts(self._committed_text, newly_committed)
                    self._mic.drop_front_samples(int(drop_sec * SAMPLE_RATE))

                self._emit_combined(live_text, final=False)

            # Finalize remaining audio tail with slightly higher accuracy (beam_size=2)
            self.state_changed.emit("finalizing", "Finalizing…")
            final_audio = self._mic.stop() if self._mic else None
            self._mic = None

            tail_text = ""
            if final_audio is not None and len(final_audio) >= 3200:
                prompt_hint = join_transcript_parts(self._prefix_text, self._committed_text)
                segs = self._stt.transcribe_array(final_audio, initial_prompt=prompt_hint, beam_size=2)
                tail_text = " ".join(s.text for s in segs if s.text).strip()

            self._emit_combined(tail_text, final=True)
            self.state_changed.emit("idle", "")
        except Exception as exc:
            if self._mic is not None:
                try:
                    self._mic.stop()
                except Exception:
                    pass
                self._mic = None
            self.state_changed.emit("error", "Mic error")
            self.error_occurred.emit(f"Voice dictation error:\n{exc}")
        finally:
            self._active = False
