"""Real-time manual-toggle voice dictator with audio cleaning, voiceprint lock, and startup pre-warm."""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from voice.audio_cleaner import AudioCleaner
from voice.mic_stream import SAMPLE_RATE, MicStream
from voice.stt_engine import LocalSTTEngine, SegmentResult
from voice.voiceprint import DEFAULT_THRESHOLD, VoiceprintManager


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
    """Manual start/stop live voice dictation controller with audio cleaning & voiceprint lock."""

    # ('idle'|'loading'|'listening'|'filtered'|'finalizing'|'error', label)
    state_changed = Signal(str, str)
    transcript_updated = Signal(str)    # full live transcript so far (prefix + committed + live)
    final_ready = Signal(str)           # final complete transcript when user stops mic
    level_changed = Signal(float)       # 0.0..1.0 mic amplitude
    speaker_score = Signal(float, bool) # (cosine_similarity, is_owner)
    error_occurred = Signal(str)

    def __init__(
        self,
        *,
        model_size: str = "large-v3-turbo",
        poll_interval_sec: float = 1.2,
        min_speech_rms: float = 0.008,
        clean_audio: bool = True,
        voiceprint_enabled: bool = True,
        voiceprint_threshold: float = DEFAULT_THRESHOLD,
        voiceprint_path: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._stt = LocalSTTEngine(model_size=model_size)
        self.cleaner = AudioCleaner(enable_neural=True)
        self.voiceprint = VoiceprintManager(voiceprint_path=voiceprint_path)

        self._poll_interval = poll_interval_sec
        self._min_speech_rms = min_speech_rms
        self._clean_audio = clean_audio
        self._voiceprint_enabled = voiceprint_enabled
        self._voiceprint_threshold = float(voiceprint_threshold)

        self._mic: MicStream | None = None
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._prewarm_lock = threading.Lock()
        self._prewarm_running = False
        self._active = False
        self._prefix_text = ""
        self._committed_text = ""
        self._last_emitted = ""
        self._has_verified_live_speech = False

    @property
    def is_listening(self) -> bool:
        return self._active

    def set_model_size(self, model_size: str) -> None:
        self._stt.configure(model_size)

    def configure(
        self,
        *,
        model_size: str | None = None,
        clean_audio: bool | None = None,
        voiceprint_enabled: bool | None = None,
        voiceprint_threshold: float | None = None,
    ) -> None:
        if model_size is not None:
            self._stt.configure(model_size)
        if clean_audio is not None:
            self._clean_audio = bool(clean_audio)
        if voiceprint_enabled is not None:
            self._voiceprint_enabled = bool(voiceprint_enabled)
        if voiceprint_threshold is not None:
            self._voiceprint_threshold = max(0.25, min(0.90, float(voiceprint_threshold)))

    def prewarm_async(self) -> None:
        """Warm Whisper, GTCRN denoiser, and speaker verifier in a low-priority daemon thread."""
        with self._prewarm_lock:
            if self._prewarm_running:
                return
            self._prewarm_running = True

        def _worker() -> None:
            try:
                try:
                    self._stt.ensure_loaded()
                except Exception:
                    pass
                if self._clean_audio:
                    try:
                        self.cleaner.ensure_loaded()
                    except Exception:
                        pass
                if self._voiceprint_enabled and self.voiceprint.is_enrolled():
                    try:
                        self.voiceprint.load_voiceprint()
                        self.voiceprint.ensure_loaded()
                    except Exception:
                        pass
            finally:
                with self._prewarm_lock:
                    self._prewarm_running = False

        threading.Thread(target=_worker, name="TaraVoicePrewarm", daemon=True).start()

    def start(self, existing_text: str = "") -> None:
        """Start manual live dictation; appends cleanly after `existing_text`."""
        if self._active:
            return
        self._prefix_text = existing_text.strip()
        self._committed_text = ""
        self._last_emitted = ""
        self._has_verified_live_speech = False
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

    def _voiceprint_active(self) -> bool:
        return self._voiceprint_enabled and self.voiceprint.is_enrolled()

    def _run_session(self) -> None:
        try:
            # Verify core dependencies are installed cleanly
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

            # If already pre-warmed, ensure_loaded() returns in <1ms!
            if self._stt._model is None or self._stt._loaded_size != self._stt.model_size:
                self.state_changed.emit("loading", f"Loading Whisper ({self._stt.model_size})…")
            self._stt.ensure_loaded()

            if self._clean_audio:
                self.cleaner.ensure_loaded()
            if self._voiceprint_active():
                self.voiceprint.load_voiceprint()
                self.voiceprint.ensure_loaded()

            import numpy as np

            self._mic = MicStream(on_level=self.level_changed.emit)
            self._mic.start()
            self.state_changed.emit("listening", "Listening…")
            was_filtered = False
            clean_buf = np.zeros(0, dtype=np.float32)

            while not self._stop_event.wait(self._poll_interval):
                new_chunk = self._mic.drain()
                if len(new_chunk) > 0:
                    chunk_rms = float(np.sqrt(np.mean(new_chunk * new_chunk)))
                    # Only run GTCRN neural cleaning on chunks that actually have energy above floor
                    if self._clean_audio and chunk_rms >= self._min_speech_rms * 0.5:
                        cleaned_chunk = self.cleaner.clean(new_chunk)
                    else:
                        cleaned_chunk = new_chunk
                    clean_buf = (
                        np.concatenate([clean_buf, cleaned_chunk])
                        if len(clean_buf) > 0
                        else cleaned_chunk
                    )

                dur = len(clean_buf) / float(SAMPLE_RATE)
                if dur < 0.45:
                    continue

                rms = float(np.sqrt(np.mean(clean_buf * clean_buf))) if len(clean_buf) else 0.0
                if rms < self._min_speech_rms:
                    continue

                # Stage 2: Voiceprint Lock gate (ignore TV / background speakers)
                if self._voiceprint_active():
                    # Check the most recent 3.5s so speaker transitions respond fast
                    verify_slice = clean_buf[-int(SAMPLE_RATE * 3.5) :]
                    is_owner, score = self.voiceprint.verify(
                        verify_slice,
                        threshold=self._voiceprint_threshold,
                        min_voiced_sec=0.50,
                    )
                    if is_owner is not None:
                        self.speaker_score.emit(score, is_owner)
                    if is_owner is False:
                        was_filtered = True
                        self.state_changed.emit("filtered", f"bg ignored ({score:.2f})")
                        # Trim rejected background chatter if no verified owner speech is buffered yet
                        if not self._has_verified_live_speech:
                            keep_tail = int(SAMPLE_RATE * 0.35)
                            if len(clean_buf) > keep_tail:
                                clean_buf = clean_buf[-keep_tail:].copy()
                        continue
                    elif is_owner is True:
                        self._has_verified_live_speech = True
                        if was_filtered:
                            was_filtered = False
                            self.state_changed.emit("listening", "Listening…")

                prompt_hint = join_transcript_parts(self._prefix_text, self._committed_text)
                segs = self._stt.transcribe_array(clean_buf, initial_prompt=prompt_hint, beam_size=1)
                newly_committed, live_text, drop_sec = split_commit_window(segs, dur)

                if newly_committed and drop_sec > 0.0:
                    self._committed_text = join_transcript_parts(self._committed_text, newly_committed)
                    drop_samples = int(drop_sec * SAMPLE_RATE)
                    clean_buf = clean_buf[drop_samples:].copy() if drop_samples < len(clean_buf) else np.zeros(0, dtype=np.float32)
                    if not live_text:
                        self._has_verified_live_speech = False

                self._emit_combined(live_text, final=False)

            # Finalize remaining audio tail with slightly higher accuracy (beam_size=2)
            self.state_changed.emit("finalizing", "Finalizing…")
            final_tail = self._mic.stop() if self._mic else None
            self._mic = None

            if final_tail is not None and len(final_tail) > 0:
                tail_rms = float(np.sqrt(np.mean(final_tail * final_tail)))
                if self._clean_audio and tail_rms >= self._min_speech_rms * 0.5:
                    final_tail = self.cleaner.clean(final_tail)
                clean_buf = (
                    np.concatenate([clean_buf, final_tail])
                    if len(clean_buf) > 0
                    else final_tail
                )

            tail_text = ""
            if len(clean_buf) >= 3200:
                rms = float(np.sqrt(np.mean(clean_buf * clean_buf)))
                if rms >= self._min_speech_rms:
                    allow_final = True
                    if self._voiceprint_active() and not self._has_verified_live_speech:
                        is_owner, score = self.voiceprint.verify(
                            clean_buf,
                            threshold=self._voiceprint_threshold,
                            min_voiced_sec=0.50,
                        )
                        if is_owner is not None:
                            self.speaker_score.emit(score, is_owner)
                        if is_owner is False:
                            allow_final = False

                    if allow_final:
                        prompt_hint = join_transcript_parts(self._prefix_text, self._committed_text)
                        segs = self._stt.transcribe_array(
                            clean_buf, initial_prompt=prompt_hint, beam_size=2
                        )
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
