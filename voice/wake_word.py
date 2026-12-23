"""Always-on local 'Hey TARA!' wake-word listener (sherpa-onnx KWS + WeSpeaker voiceprint gate)."""

from __future__ import annotations

import collections
import re
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, Signal

from voice.audio_cleaner import AudioCleaner
from voice.mic_stream import SAMPLE_RATE
from voice.model_store import ensure_kws_model
from voice.voiceprint import DEFAULT_THRESHOLD, VoiceprintManager

if TYPE_CHECKING:
    import numpy as np

DEFAULT_WAKE_PHRASE = "Hey TARA"
DEFAULT_KWS_THRESHOLD = 0.25  # lower = easier to trigger, higher = stricter
DEFAULT_KWS_SCORE = 1.5       # boost score so custom names like TARA survive beam search cleanly
KEYWORDS_CACHE_FILE = Path.home() / ".tara" / "wake_keywords.txt"


def load_token_vocab(tokens_path: Path) -> set[str]:
    """Load valid BPE token symbols from sherpa-onnx tokens.txt."""
    vocab: set[str] = set()
    for line in tokens_path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.strip().split()
        if parts:
            vocab.add(parts[0])
    return vocab


def encode_phrase_to_bpe(phrase: str, vocab: set[str]) -> tuple[str, str]:
    """Encode an English wake phrase (e.g. 'Hey TARA') into space-separated BPE tokens from `vocab`.

    Returns `(bpe_tokens_line, clean_label)` suitable for sherpa-onnx `keywords.txt`, e.g.:
      ('▁HE Y ▁TA RA', 'HEY_TARA')
    Uses greedy longest-match over `tokens.txt` so zero external `sentencepiece` wheel is required.
    """
    cleaned = re.sub(r"[^A-Za-z0-9'\s]+", " ", (phrase or "").upper()).strip()
    words = [w for w in cleaned.split() if w]
    if not words:
        words = ["HEY", "TARA"]

    out_tokens: list[str] = []
    for word in words:
        piece = f"\u2581{word}"  # SentencePiece word-initial marker ▁
        i = 0
        n = len(piece)
        while i < n:
            matched = ""
            # Greedy longest match against model's actual tokens.txt vocabulary
            for j in range(n, i, -1):
                cand = piece[i:j]
                if cand in vocab:
                    matched = cand
                    break
            if matched:
                out_tokens.append(matched)
                i += len(matched)
            else:
                # Skip unknown char (e.g. punctuation) rather than failing sherpa-onnx InitKeywords
                i += 1

    label = "_".join(words)
    return " ".join(out_tokens), label


def build_keywords_file(
    phrases_csv: str,
    tokens_path: Path,
    dest_path: Path | None = None,
) -> Path:
    """Write a valid sherpa-onnx keywords file from one or more comma-separated wake phrases."""
    vocab = load_token_vocab(tokens_path)
    raw_phrases = [p.strip() for p in (phrases_csv or DEFAULT_WAKE_PHRASE).split(",") if p.strip()]
    if not raw_phrases:
        raw_phrases = [DEFAULT_WAKE_PHRASE]

    lines: list[str] = []
    seen: set[str] = set()
    for p in raw_phrases:
        bpe, label = encode_phrase_to_bpe(p, vocab)
        if bpe and bpe not in seen:
            seen.add(bpe)
            lines.append(f"{bpe} @{label}")

    if not lines:
        bpe, label = encode_phrase_to_bpe(DEFAULT_WAKE_PHRASE, vocab)
        lines.append(f"{bpe} @{label}")

    target = dest_path or KEYWORDS_CACHE_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def play_wake_chime_async() -> None:
    """Play a soft, non-blocking two-note confirmation chime on Windows."""

    def _beep() -> None:
        try:
            import winsound

            winsound.Beep(660, 75)
            winsound.Beep(880, 95)
        except Exception:
            pass

    threading.Thread(target=_beep, name="TaraWakeChime", daemon=True).start()


class WakeWordListener(QObject):
    """Low-CPU always-on local wake-word engine with optional WeSpeaker voiceprint gate."""

    # ('off'|'loading'|'listening'|'paused'|'error', label)
    state_changed = Signal(str, str)
    wake_detected = Signal(str, float)   # (phrase_label, voiceprint_score_or_-1)
    wake_rejected = Signal(str, float)   # (phrase_label, voiceprint_score)

    def __init__(
        self,
        *,
        wake_phrase: str = DEFAULT_WAKE_PHRASE,
        kws_threshold: float = DEFAULT_KWS_THRESHOLD,
        kws_score: float = DEFAULT_KWS_SCORE,
        voiceprint: VoiceprintManager | None = None,
        cleaner: AudioCleaner | None = None,
        voiceprint_enabled: bool = True,
        voiceprint_threshold: float = DEFAULT_THRESHOLD,
        clean_audio: bool = True,
        cooldown_sec: float = 2.5,
        models_dir: Path | None = None,
        keywords_path: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._wake_phrase = (wake_phrase or DEFAULT_WAKE_PHRASE).strip()
        self._kws_threshold = float(kws_threshold)
        self._kws_score = float(kws_score)
        self._voiceprint = voiceprint or VoiceprintManager()
        self._cleaner = cleaner or AudioCleaner(enable_neural=True)
        self._voiceprint_enabled = bool(voiceprint_enabled)
        self._voiceprint_threshold = float(voiceprint_threshold)
        self._clean_audio = bool(clean_audio)
        self._cooldown_sec = float(cooldown_sec)
        self._models_dir = models_dir
        self._keywords_path = keywords_path or KEYWORDS_CACHE_FILE

        self._lock = threading.Lock()
        self._kws: Any = None
        self._enabled = False
        self._paused = False
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._last_trigger_ts = 0.0

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    @property
    def wake_phrase(self) -> str:
        return self._wake_phrase

    def configure(
        self,
        *,
        enabled: bool | None = None,
        wake_phrase: str | None = None,
        kws_threshold: float | None = None,
        voiceprint_enabled: bool | None = None,
        voiceprint_threshold: float | None = None,
        clean_audio: bool | None = None,
    ) -> None:
        reload_kws = False
        if wake_phrase is not None:
            clean = wake_phrase.strip() or DEFAULT_WAKE_PHRASE
            if clean != self._wake_phrase:
                self._wake_phrase = clean
                reload_kws = True
        if kws_threshold is not None:
            val = max(0.05, min(0.80, float(kws_threshold)))
            if abs(val - self._kws_threshold) > 1e-4:
                self._kws_threshold = val
                reload_kws = True
        if voiceprint_enabled is not None:
            self._voiceprint_enabled = bool(voiceprint_enabled)
        if voiceprint_threshold is not None:
            self._voiceprint_threshold = max(0.25, min(0.90, float(voiceprint_threshold)))
        if clean_audio is not None:
            self._clean_audio = bool(clean_audio)

        if reload_kws:
            with self._lock:
                self._kws = None

        target_enabled = self._enabled if enabled is None else bool(enabled)
        if target_enabled and (not self._enabled or reload_kws):
            self.stop()
            self.start()
        elif not target_enabled and self._enabled:
            self.stop()

    def ensure_loaded(self) -> bool:
        """Download (if needed) and load the ~17 MB English Zipformer KWS model."""
        with self._lock:
            if self._kws is not None:
                return True
            try:
                import sherpa_onnx

                model_dir = ensure_kws_model(self._models_dir)
                tokens = model_dir / "tokens.txt"
                encoder = next(model_dir.glob("encoder*.int8.onnx"), None) or next(model_dir.glob("encoder*.onnx"))
                decoder = next(model_dir.glob("decoder*.onnx"))
                joiner = next(model_dir.glob("joiner*.int8.onnx"), None) or next(model_dir.glob("joiner*.onnx"))

                kw_file = build_keywords_file(self._wake_phrase, tokens, self._keywords_path)
                self._kws = sherpa_onnx.KeywordSpotter(
                    tokens=str(tokens),
                    encoder=str(encoder),
                    decoder=str(decoder),
                    joiner=str(joiner),
                    keywords_file=str(kw_file),
                    num_threads=1,
                    sample_rate=SAMPLE_RATE,
                    feature_dim=80,
                    max_active_paths=4,
                    keywords_score=self._kws_score,
                    keywords_threshold=self._kws_threshold,
                    num_trailing_blanks=1,
                    provider="cpu",
                )
                return True
            except Exception:
                self._kws = None
                return False

    def start(self) -> None:
        if self._enabled and self._worker is not None and self._worker.is_alive():
            return
        self._enabled = True
        self._paused = False
        self._stop_event.clear()
        self._worker = threading.Thread(
            target=self._run_loop,
            name="TaraWakeWordListener",
            daemon=True,
        )
        self._worker.start()

    def stop(self) -> None:
        self._enabled = False
        self._paused = False
        self._stop_event.set()
        w = self._worker
        self._worker = None
        if w is not None and w.is_alive() and threading.current_thread() is not w:
            w.join(timeout=2.0)
        self.state_changed.emit("off", "Wake word off")

    def pause(self) -> None:
        """Temporarily yield the microphone while dictation or voice enrollment is active."""
        if not self._enabled or self._paused:
            return
        self._paused = True
        self._stop_event.set()
        w = self._worker
        self._worker = None
        if w is not None and w.is_alive() and threading.current_thread() is not w:
            w.join(timeout=1.5)
        self.state_changed.emit("paused", "Wake paused")

    def resume(self) -> None:
        """Resume background wake-word listening after dictation/enrollment completes."""
        if not self._enabled or not self._paused:
            return
        self._paused = False
        self._stop_event.clear()
        self._worker = threading.Thread(
            target=self._run_loop,
            name="TaraWakeWordListener",
            daemon=True,
        )
        self._worker.start()

    def _verify_owner_for_wake(self, recent_audio: np.ndarray) -> tuple[bool, float]:
        """Run optional WeSpeaker voiceprint check on the 1.8s clip containing the wake phrase."""
        if not (self._voiceprint_enabled and self._voiceprint.is_enrolled()):
            return True, -1.0

        clip = self._cleaner.clean(recent_audio) if self._clean_audio else recent_audio
        # Short 2-word wake phrases have slightly lower cosine scores than long sentences
        wake_vp_thresh = max(0.35, self._voiceprint_threshold - 0.06)
        is_owner, score = self._voiceprint.verify(
            clip,
            threshold=wake_vp_thresh,
            sample_rate=SAMPLE_RATE,
            min_voiced_sec=0.35,
        )
        if is_owner is False:
            return False, score
        # If True (or None when clip was too brief/quiet to score), allow wake smoothly
        return True, score

    def _run_loop(self) -> None:
        try:
            import numpy as np
            import sounddevice as sd
        except ImportError:
            self.state_changed.emit("error", "Audio deps missing")
            return

        self.state_changed.emit("loading", "Loading wake word…")
        if not self.ensure_loaded():
            self.state_changed.emit("error", "Wake model unavailable")
            return

        if self._voiceprint_enabled and self._voiceprint.is_enrolled():
            self._voiceprint.load_voiceprint()
            self._voiceprint.ensure_loaded()

        chunk_queue: collections.deque[np.ndarray] = collections.deque(maxlen=40)
        ring_2s: collections.deque[np.ndarray] = collections.deque(maxlen=20)
        data_event = threading.Event()

        def _mic_cb(indata, frames, time_info, status) -> None:
            mono = np.asarray(indata[:, 0], dtype=np.float32).copy()
            chunk_queue.append(mono)
            ring_2s.append(mono)
            data_event.set()

        stream = None
        try:
            with self._lock:
                kws = self._kws
            if kws is None:
                return
            kws_stream = kws.create_stream()

            stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="float32",
                blocksize=int(SAMPLE_RATE * 0.10),  # 100ms chunks
                callback=_mic_cb,
            )
            stream.start()
            self.state_changed.emit("listening", f'Listening for "{self._wake_phrase}"')

            while not self._stop_event.is_set():
                if not data_event.wait(timeout=0.15):
                    continue
                data_event.clear()

                while chunk_queue and not self._stop_event.is_set():
                    chunk = chunk_queue.popleft()
                    kws_stream.accept_waveform(SAMPLE_RATE, chunk)
                    while kws.is_ready(kws_stream):
                        kws.decode_stream(kws_stream)
                        detected = (kws.get_result(kws_stream) or "").strip()
                        if detected:
                            kws.reset_stream(kws_stream)
                            now = time.monotonic()
                            if now - self._last_trigger_ts < self._cooldown_sec:
                                continue

                            label = detected.replace("_", " ").strip()
                            recent = (
                                np.concatenate(list(ring_2s))
                                if ring_2s
                                else chunk
                            )
                            allowed, score = self._verify_owner_for_wake(recent)
                            if not allowed:
                                self.wake_rejected.emit(label, score)
                                continue

                            self._last_trigger_ts = now
                            play_wake_chime_async()
                            self.wake_detected.emit(label, score)
                            # Yield mic promptly if listener gets paused by main controller
                            break
        except Exception:
            if not self._stop_event.is_set():
                self.state_changed.emit("error", "Wake mic error")
        finally:
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
