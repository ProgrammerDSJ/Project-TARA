"""Warm local Speech-to-Text engine powered by faster-whisper (100% offline, zero API key)."""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import numpy as np

WHISPER_MODELS: list[tuple[str, str]] = [
    ("large-v3-turbo", "Whisper Large-v3-Turbo (Best Accuracy + Fast on GPU — Recommended)"),
    ("distil-large-v3", "Distil-Whisper Large-v3 (Fast English, High Accuracy)"),
    ("small", "Whisper Small (Multilingual CPU/GPU Balanced)"),
    ("base", "Whisper Base (Lightweight CPU Fallback)"),
]

DEFAULT_DOMAIN_PROMPT = (
    "TARA, Project TARA, Antigravity, Obsidian, MCP, Cursor, Claude Code, Codex, Ollama, "
    "Python, PySide6, GitHub, Spotify, WhatsApp, Telegram."
)


@dataclass
class SegmentResult:
    start: float
    end: float
    text: str


def _register_venv_nvidia_dlls() -> None:
    """If nvidia-cublas-cu12 / nvidia-cudnn-cu12 wheels exist in venv, register their bin dirs."""
    site = Path(sys.executable).resolve().parents[1] / "Lib" / "site-packages" / "nvidia"
    if not site.exists():
        return
    for sub in ("cublas", "cudnn", "cuda_runtime"):
        bin_dir = site / sub / "bin"
        if bin_dir.is_dir():
            try:
                os.add_dll_directory(str(bin_dir))
            except Exception:
                pass
            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")


def _cuda_runtime_available() -> bool:
    """Return True only if an NVIDIA GPU is present AND cublas64_12.dll can actually load."""
    try:
        _register_venv_nvidia_dlls()
        import ctranslate2

        if ctranslate2.get_cuda_device_count() <= 0:
            return False
        ctypes.WinDLL("cublas64_12.dll")
        return True
    except Exception:
        return False


def _is_cuda_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in ("cublas", "cudnn", "cuda", "curand", "cufft"))


class LocalSTTEngine:
    """Lazy-loaded, warm-in-RAM faster-whisper transcriber with automatic CPU fallback."""

    def __init__(self, model_size: str = "large-v3-turbo", compute_type: str = "int8") -> None:
        self.model_size = model_size or "large-v3-turbo"
        self.compute_type = compute_type
        self._model: Any = None
        self._loaded_size: str = ""
        self._loaded_device: str = ""
        self._force_cpu: bool = False
        self._lock = threading.Lock()

    def configure(self, model_size: str) -> None:
        clean = (model_size or "base").strip()
        if clean != self.model_size:
            with self._lock:
                self.model_size = clean
                self._model = None
                self._loaded_size = ""

    def _load_model_locked(self, force_cpu: bool = False) -> Any:
        from faster_whisper import WhisperModel

        use_cuda = (not force_cpu) and (not self._force_cpu) and _cuda_runtime_available()
        if use_cuda:
            try:
                self._model = WhisperModel(self.model_size, device="cuda", compute_type="float16")
                self._loaded_size = self.model_size
                self._loaded_device = "cuda"
                return self._model
            except Exception:
                self._force_cpu = True

        self._model = WhisperModel(self.model_size, device="cpu", compute_type=self.compute_type)
        self._loaded_size = self.model_size
        self._loaded_device = "cpu"
        return self._model

    def ensure_loaded(self) -> Any:
        with self._lock:
            if self._model is not None and self._loaded_size == self.model_size:
                return self._model
            return self._load_model_locked()

    def _switch_to_cpu(self) -> Any:
        with self._lock:
            self._force_cpu = True
            return self._load_model_locked(force_cpu=True)

    def transcribe_array(
        self,
        audio_f32: np.ndarray,
        *,
        initial_prompt: str = "",
        beam_size: int = 1,
    ) -> list[SegmentResult]:
        if audio_f32 is None or len(audio_f32) < 3200:  # < 0.2s
            return []

        model = self.ensure_loaded()
        prompt_seed = (
            f"{DEFAULT_DOMAIN_PROMPT} {initial_prompt.strip()[-180:]}"
            if initial_prompt.strip()
            else DEFAULT_DOMAIN_PROMPT
        )
        kwargs: dict[str, Any] = {
            "beam_size": beam_size,
            "vad_filter": True,  # Suppress silence hallucinations without stopping manual mic capture
            "vad_parameters": {"min_silence_duration_ms": 400},
            "condition_on_previous_text": False,
            "no_speech_threshold": 0.65,
            "initial_prompt": prompt_seed,
        }

        try:
            segments_iter, _info = model.transcribe(audio_f32, **kwargs)
            return self._collect(segments_iter)
        except Exception as exc:
            # If CUDA failed lazily during first forward pass (e.g. missing cublas/cudnn), retry on CPU
            if self._loaded_device == "cuda" or _is_cuda_error(exc):
                cpu_model = self._switch_to_cpu()
                segments_iter, _info = cpu_model.transcribe(audio_f32, **kwargs)
                return self._collect(segments_iter)
            raise

    @staticmethod
    def _collect(segments_iter: Any) -> list[SegmentResult]:
        results: list[SegmentResult] = []
        for seg in segments_iter:
            txt = (seg.text or "").strip()
            if txt:
                results.append(
                    SegmentResult(
                        start=float(seg.start),
                        end=float(seg.end),
                        text=txt,
                    )
                )
        return results
