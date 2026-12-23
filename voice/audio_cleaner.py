"""Real-time local audio cleaning, denoising (GTCRN / DSP fallback), and voice leveling."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import numpy as np

from voice.model_store import ensure_gtcrn_model

SAMPLE_RATE = 16000


class AudioCleaner:
    """Cleans 16kHz mono float32 microphone audio before STT and speaker verification.

    Pipeline:
      1. 85 Hz 4th-order Butterworth high-pass filter (removes AC hum, desk rumble, DC offset)
      2. Neural speech enhancement via sherpa-onnx GTCRN (~535 KB ONNX, ~15ms CPU)
         with automatic pure-DSP spectral noise-gate fallback if offline/unavailable
      3. Gentle RMS voice leveling + soft-knee tanh limiter (consistent voice modulation
         without boosting silent room noise)
    """

    def __init__(
        self,
        *,
        sample_rate: int = SAMPLE_RATE,
        highpass_hz: float = 85.0,
        target_rms: float = 0.085,
        max_gain: float = 4.0,
        min_active_rms: float = 0.004,
        enable_neural: bool = True,
        models_dir: Path | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.highpass_hz = highpass_hz
        self.target_rms = target_rms
        self.max_gain = max_gain
        self.min_active_rms = min_active_rms
        self.enable_neural = enable_neural
        self._models_dir = models_dir

        self._lock = threading.Lock()
        self._denoiser: Any = None
        self._neural_attempted = False
        self._sos_hp: Any = None

    def _get_highpass_sos(self) -> Any:
        if self._sos_hp is not None:
            return self._sos_hp
        try:
            from scipy.signal import butter

            self._sos_hp = butter(
                4,
                self.highpass_hz,
                btype="highpass",
                fs=self.sample_rate,
                output="sos",
            )
            return self._sos_hp
        except Exception:
            return None

    def ensure_loaded(self) -> bool:
        """Warm up the GTCRN neural speech denoiser (safe to call from background thread)."""
        if not self.enable_neural:
            return False
        with self._lock:
            if self._denoiser is not None:
                return True
            if self._neural_attempted:
                return False
            self._neural_attempted = True
            try:
                import sherpa_onnx

                model_path = ensure_gtcrn_model(self._models_dir)
                cfg = sherpa_onnx.OfflineSpeechDenoiserConfig(
                    model=sherpa_onnx.OfflineSpeechDenoiserModelConfig(
                        gtcrn=sherpa_onnx.OfflineSpeechDenoiserGtcrnModelConfig(
                            model=str(model_path),
                        ),
                        num_threads=1,
                        debug=False,
                        provider="cpu",
                    )
                )
                denoiser = sherpa_onnx.OfflineSpeechDenoiser(cfg)
                # Warm up ONNX execution graph once so the first live speech chunk has zero JIT stall
                import numpy as np

                denoiser(np.zeros(3200, dtype=np.float32), self.sample_rate)
                self._denoiser = denoiser
                return True
            except Exception:
                self._denoiser = None
                return False

    @property
    def neural_active(self) -> bool:
        return self._denoiser is not None

    def _highpass(self, audio: np.ndarray) -> np.ndarray:
        import numpy as np

        if len(audio) < 32:
            return audio
        # Always remove DC offset first
        out = audio - float(np.mean(audio))
        sos = self._get_highpass_sos()
        if sos is not None:
            try:
                from scipy.signal import sosfilt

                return np.asarray(sosfilt(sos, out), dtype=np.float32)
            except Exception:
                pass
        return out.astype(np.float32, copy=False)

    def _dsp_denoise_fallback(self, audio: np.ndarray) -> np.ndarray:
        """Fast pure-NumPy spectral subtraction fallback when neural GTCRN is unavailable."""
        import numpy as np

        n_fft = 512
        hop = 160
        if len(audio) < n_fft:
            return audio

        # Estimate noise floor from the quietest 20% of short frames
        n_frames = 1 + (len(audio) - n_fft) // hop
        if n_frames < 4:
            return audio

        window = np.hanning(n_fft).astype(np.float32)
        frames = np.lib.stride_tricks.as_strided(
            audio,
            shape=(n_frames, n_fft),
            strides=(audio.strides[0] * hop, audio.strides[0]),
        ).copy()
        spec = np.fft.rfft(frames * window, axis=1)
        mag = np.abs(spec)
        phase = np.angle(spec)

        frame_energy = np.mean(mag * mag, axis=1)
        k = max(1, int(n_frames * 0.2))
        quiet_idx = np.argpartition(frame_energy, k)[:k]
        noise_profile = np.mean(mag[quiet_idx], axis=0, keepdims=True)

        # Gentle spectral subtraction with musical-noise floor
        clean_mag = np.maximum(mag - 1.15 * noise_profile, 0.12 * mag)
        clean_spec = clean_mag * np.exp(1j * phase)
        rec_frames = np.fft.irfft(clean_spec, n=n_fft, axis=1) * window

        out = np.zeros(len(audio), dtype=np.float32)
        norm = np.zeros(len(audio), dtype=np.float32)
        w2 = window * window
        for i in range(n_frames):
            start = i * hop
            out[start : start + n_fft] += rec_frames[i]
            norm[start : start + n_fft] += w2
        mask = norm > 1e-6
        out[mask] /= norm[mask]
        return out

    def _level_and_limit(self, audio: np.ndarray) -> np.ndarray:
        """Normalize active voice RMS gently and soft-limit peaks to [-0.98, 0.98]."""
        import numpy as np

        if len(audio) == 0:
            return audio

        # Compute RMS over frames above noise floor so pauses don't skew loudness
        frame_len = 320  # 20ms at 16kHz
        n_frames = len(audio) // frame_len
        if n_frames >= 2:
            framed = audio[: n_frames * frame_len].reshape(n_frames, frame_len)
            frame_rms = np.sqrt(np.mean(framed * framed, axis=1))
            active = frame_rms[frame_rms >= self.min_active_rms]
            ref_rms = float(np.percentile(active, 75)) if len(active) else float(np.sqrt(np.mean(audio * audio)))
        else:
            ref_rms = float(np.sqrt(np.mean(audio * audio)))

        if ref_rms < self.min_active_rms:
            return np.clip(audio, -1.0, 1.0).astype(np.float32, copy=False)

        gain = min(self.max_gain, max(0.35, self.target_rms / max(ref_rms, 1e-6)))
        leveled = audio * gain
        # Soft-knee tanh limiter prevents harsh clipping on loud plosives
        peak = float(np.max(np.abs(leveled)))
        if peak > 0.92:
            leveled = np.tanh(leveled * 1.15) / np.tanh(1.15)
        return np.clip(leveled, -0.99, 0.99).astype(np.float32, copy=False)

    def clean(self, audio_f32: np.ndarray, *, sample_rate: int | None = None) -> np.ndarray:
        """Clean, denoise, and gently level a 1-D float32 audio array."""
        import numpy as np

        if audio_f32 is None or len(audio_f32) == 0:
            return np.zeros(0, dtype=np.float32)

        sr = sample_rate or self.sample_rate
        arr = np.asarray(audio_f32, dtype=np.float32).reshape(-1)
        if len(arr) < 160:
            return arr.copy()

        # Stage 1: High-pass rumble / hum / DC removal
        out = self._highpass(arr)

        # Stage 2: Neural GTCRN denoising (or fast DSP fallback)
        used_neural = False
        if self.enable_neural and sr == 16000:
            if self._denoiser is None and not self._neural_attempted:
                self.ensure_loaded()
            if self._denoiser is not None:
                try:
                    with self._lock:
                        res = self._denoiser(out, sr)
                    denoised = np.asarray(res.samples, dtype=np.float32)
                    if len(denoised) > 0:
                        out = denoised
                        used_neural = True
                except Exception:
                    used_neural = False

        if not used_neural:
            out = self._dsp_denoise_fallback(out)

        # Stage 3: Gentle voice leveling & soft peak limiting
        return self._level_and_limit(out)
