"""Live 16kHz mono microphone capture using sounddevice (no silence auto-stop)."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    import numpy as np

SAMPLE_RATE = 16000


def list_input_microphones() -> list[tuple[int, str]]:
    """Return [(device_index, device_name), ...] for available microphone inputs."""
    try:
        import sounddevice as sd

        out: list[tuple[int, str]] = []
        for idx, dev in enumerate(sd.query_devices()):
            if dev.get("max_input_channels", 0) > 0:
                out.append((idx, str(dev.get("name", f"Mic {idx}"))))
        return out
    except Exception:
        return []


class MicStream:
    """Thread-safe rolling 16kHz float32 audio buffer fed directly from the microphone."""

    def __init__(
        self,
        *,
        sample_rate: int = SAMPLE_RATE,
        device: int | str | None = None,
        on_level: Callable[[float], None] | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.device = device
        self._on_level = on_level
        self._lock = threading.Lock()
        self._chunks: list[np.ndarray] = []
        self._total_samples: int = 0
        self._stream = None

    @property
    def is_running(self) -> bool:
        return self._stream is not None

    def start(self) -> None:
        import sounddevice as sd

        if self._stream is not None:
            return
        with self._lock:
            self._chunks.clear()
            self._total_samples = 0

        def _callback(indata, frames, time_info, status) -> None:
            import numpy as np

            mono = np.asarray(indata[:, 0], dtype=np.float32).copy()
            with self._lock:
                self._chunks.append(mono)
                self._total_samples += len(mono)
            if self._on_level is not None and len(mono) > 0:
                rms = float(np.sqrt(np.mean(mono * mono)))
                self._on_level(min(1.0, rms * 8.0))

        kwargs = {
            "samplerate": self.sample_rate,
            "channels": 1,
            "dtype": "float32",
            "blocksize": int(self.sample_rate * 0.05),  # 50ms chunks
            "callback": _callback,
        }
        if self.device not in (None, "", -1):
            kwargs["device"] = self.device

        self._stream = sd.InputStream(**kwargs)
        self._stream.start()

    def stop(self) -> np.ndarray:
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        return self.snapshot()

    def snapshot(self) -> np.ndarray:
        """Return a contiguous copy of all uncommitted audio samples currently in the buffer."""
        import numpy as np

        with self._lock:
            if not self._chunks:
                return np.zeros(0, dtype=np.float32)
            return np.concatenate(self._chunks)

    def drain(self) -> np.ndarray:
        """Atomically pop and return all newly recorded audio samples since the last drain."""
        import numpy as np

        with self._lock:
            if not self._chunks:
                return np.zeros(0, dtype=np.float32)
            out = np.concatenate(self._chunks)
            self._chunks.clear()
            self._total_samples = 0
            return out

    def duration_seconds(self) -> float:
        with self._lock:
            return self._total_samples / float(self.sample_rate)

    def drop_front_samples(self, count: int) -> None:
        """Drop `count` already-committed samples from the front of the buffer."""
        if count <= 0:
            return
        import numpy as np

        with self._lock:
            if not self._chunks:
                return
            full = np.concatenate(self._chunks)
            if count >= len(full):
                self._chunks.clear()
                self._total_samples = 0
            else:
                remaining = full[count:].copy()
                self._chunks = [remaining]
                self._total_samples = len(remaining)
