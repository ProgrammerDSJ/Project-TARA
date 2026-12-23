"""Local speaker verification (voiceprint lock) powered by sherpa-onnx WeSpeaker ResNet34-LM."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    import numpy as np

from voice.model_store import SPEAKER_MODEL_NAME, ensure_speaker_model

SAMPLE_RATE = 16000
DEFAULT_VOICEPRINT_PATH = Path.home() / ".tara" / "voiceprint.npy"
DEFAULT_THRESHOLD = 0.55

ENROLLMENT_PHRASES: list[str] = [
    "Hey TARA, summarize what is currently on my screen and save the key points to my daily notes.",
    "Open my workspace, review our recent conversations, and help me plan the next step cleanly.",
    "Project TARA is my personal AI assistant that listens only to my voice and ignores background noise.",
]


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Compute cosine similarity between two 1-D float32 vectors."""
    import numpy as np

    va = np.asarray(a, dtype=np.float32).reshape(-1)
    vb = np.asarray(b, dtype=np.float32).reshape(-1)
    if len(va) == 0 or len(va) != len(vb):
        return 0.0
    na = float(np.linalg.norm(va))
    nb = float(np.linalg.norm(vb))
    if na < 1e-8 or nb < 1e-8:
        return 0.0
    return float(np.dot(va, vb) / (na * nb))


def extract_voiced_audio(
    audio_f32: np.ndarray,
    *,
    sample_rate: int = SAMPLE_RATE,
    frame_ms: int = 20,
    min_rms: float = 0.008,
    pad_frames: int = 3,
) -> np.ndarray:
    """Strip silent pauses so speaker embeddings focus purely on active speech."""
    import numpy as np

    arr = np.asarray(audio_f32, dtype=np.float32).reshape(-1)
    frame_len = max(1, int(sample_rate * frame_ms / 1000))
    n_frames = len(arr) // frame_len
    if n_frames == 0:
        return np.zeros(0, dtype=np.float32)

    trimmed = arr[: n_frames * frame_len].reshape(n_frames, frame_len)
    rms = np.sqrt(np.mean(trimmed * trimmed, axis=1))
    # Adaptive floor: max of absolute floor and 20% of 90th-percentile energy
    p90 = float(np.percentile(rms, 90)) if len(rms) else 0.0
    gate = max(min_rms, p90 * 0.18)
    active = rms >= gate
    if not np.any(active):
        return np.zeros(0, dtype=np.float32)

    # Dilate active mask slightly to keep word onsets/offsets natural
    dilated = active.copy()
    for offset in range(1, pad_frames + 1):
        dilated[:-offset] |= active[offset:]
        dilated[offset:] |= active[:-offset]

    return trimmed[dilated].reshape(-1).copy()


class VoiceprintManager:
    """Enrolls and verifies the owner's local voiceprint (~/.tara/voiceprint.npy)."""

    def __init__(
        self,
        *,
        voiceprint_path: Path | None = None,
        models_dir: Path | None = None,
        num_threads: int = 2,
    ) -> None:
        self.voiceprint_path = Path(voiceprint_path) if voiceprint_path else DEFAULT_VOICEPRINT_PATH
        self.meta_path = self.voiceprint_path.with_suffix(".meta.json")
        self._models_dir = models_dir
        self._num_threads = num_threads

        self._lock = threading.Lock()
        self._extractor: Any = None
        self._enrolled_vec: np.ndarray | None = None
        self._load_error: str = ""

    @property
    def last_error(self) -> str:
        return self._load_error

    def is_enrolled(self) -> bool:
        return self.voiceprint_path.exists() and self.voiceprint_path.stat().st_size > 64

    def get_metadata(self) -> dict[str, Any]:
        if not self.meta_path.exists():
            return {}
        try:
            return json.loads(self.meta_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def load_voiceprint(self) -> np.ndarray | None:
        """Load the saved normalized owner embedding from disk (cached in RAM)."""
        import numpy as np

        with self._lock:
            if self._enrolled_vec is not None:
                return self._enrolled_vec
            if not self.is_enrolled():
                return None
            try:
                vec = np.load(str(self.voiceprint_path)).astype(np.float32).reshape(-1)
                norm = float(np.linalg.norm(vec))
                if norm < 1e-8:
                    return None
                self._enrolled_vec = vec / norm
                return self._enrolled_vec
            except Exception as exc:
                self._load_error = str(exc)
                return None

    def ensure_loaded(
        self,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> bool:
        """Load WeSpeaker ResNet34-LM ONNX speaker embedding extractor into RAM."""
        with self._lock:
            if self._extractor is not None:
                return True
            try:
                import sherpa_onnx

                model_path = ensure_speaker_model(self._models_dir, on_progress=on_progress)
                cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                    model=str(model_path),
                    num_threads=self._num_threads,
                    debug=False,
                    provider="cpu",
                )
                self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
                self._load_error = ""
                return True
            except Exception as exc:
                self._load_error = str(exc)
                self._extractor = None
                return False

    def extract_embedding(
        self,
        audio_f32: np.ndarray,
        *,
        sample_rate: int = SAMPLE_RATE,
        min_voiced_sec: float = 0.45,
        trim_silence: bool = True,
    ) -> np.ndarray | None:
        """Extract an L2-normalized speaker embedding vector from 16kHz float32 audio."""
        import numpy as np

        if audio_f32 is None or len(audio_f32) == 0:
            return None

        speech = (
            extract_voiced_audio(audio_f32, sample_rate=sample_rate)
            if trim_silence
            else np.asarray(audio_f32, dtype=np.float32).reshape(-1)
        )
        if len(speech) < int(sample_rate * min_voiced_sec):
            return None

        if not self.ensure_loaded():
            return None

        with self._lock:
            stream = self._extractor.create_stream()
            stream.accept_waveform(sample_rate=sample_rate, waveform=speech)
            stream.input_finished()
            if not self._extractor.is_ready(stream):
                return None
            raw = self._extractor.compute(stream)

        vec = np.asarray(raw, dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(vec))
        if norm < 1e-8:
            return None
        return vec / norm

    def save_embedding(self, embedding: np.ndarray, *, meta: dict[str, Any] | None = None) -> Path:
        """Normalize and persist an owner speaker embedding to `voiceprint_path`."""
        import numpy as np

        vec = np.asarray(embedding, dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(vec))
        if norm < 1e-8:
            raise ValueError("Cannot save a zero-norm speaker embedding.")
        vec = vec / norm

        self.voiceprint_path.parent.mkdir(parents=True, exist_ok=True)
        np.save(str(self.voiceprint_path), vec)

        payload = {
            "model": SPEAKER_MODEL_NAME,
            "dim": int(len(vec)),
            "enrolled_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            **(meta or {}),
        }
        self.meta_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

        with self._lock:
            self._enrolled_vec = vec
        return self.voiceprint_path

    def enroll_samples(
        self,
        samples: list[np.ndarray],
        *,
        sample_rate: int = SAMPLE_RATE,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> dict[str, Any]:
        """Compute averaged L2-normalized owner voiceprint from multiple voice samples."""
        import numpy as np

        if not self.ensure_loaded(on_progress=on_progress):
            raise RuntimeError(f"Speaker model failed to load: {self._load_error}")

        embeddings: list[np.ndarray] = []
        for clip in samples:
            emb = self.extract_embedding(clip, sample_rate=sample_rate, min_voiced_sec=0.6)
            if emb is not None:
                embeddings.append(emb)

        if not embeddings:
            raise ValueError(
                "Could not detect enough clear speech in your recordings. "
                "Please speak a bit closer to the microphone and try again."
            )

        mean_vec = np.mean(np.stack(embeddings, axis=0), axis=0).astype(np.float32)
        mean_vec = mean_vec / float(np.linalg.norm(mean_vec))

        sims = [cosine_similarity(e, mean_vec) for e in embeddings]
        consistency = float(sum(sims) / len(sims))

        self.save_embedding(
            mean_vec,
            meta={
                "samples_used": len(embeddings),
                "self_consistency": round(consistency, 4),
            },
        )
        return {
            "enrolled": True,
            "path": str(self.voiceprint_path),
            "samples_used": len(embeddings),
            "dim": int(len(mean_vec)),
            "self_consistency": round(consistency, 4),
        }

    def verify(
        self,
        audio_f32: np.ndarray,
        *,
        threshold: float = DEFAULT_THRESHOLD,
        sample_rate: int = SAMPLE_RATE,
        min_voiced_sec: float = 0.50,
    ) -> tuple[bool | None, float]:
        """Verify whether `audio_f32` matches the enrolled owner voiceprint.

        Returns:
          (True, score)   — matches enrolled owner
          (False, score)  — active speech detected, but NOT the enrolled owner
          (None, 0.0)     — not enough voiced audio yet (or not enrolled / unavailable)
        """
        enrolled = self.load_voiceprint()
        if enrolled is None:
            return None, 0.0

        emb = self.extract_embedding(
            audio_f32,
            sample_rate=sample_rate,
            min_voiced_sec=min_voiced_sec,
        )
        if emb is None:
            return None, 0.0

        score = cosine_similarity(emb, enrolled)
        return (score >= threshold), score

    def clear(self) -> None:
        """Delete the saved voiceprint from disk and memory."""
        with self._lock:
            self._enrolled_vec = None
        for p in (self.voiceprint_path, self.meta_path):
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass
