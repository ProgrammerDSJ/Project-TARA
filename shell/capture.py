"""Screen capture (full & interactive region snip) and ffmpeg screen recording."""

from __future__ import annotations

import datetime as _dt
import re
import shutil
import subprocess
from pathlib import Path

import mss
from PIL import Image, ImageGrab
from PySide6.QtCore import QBuffer, QIODevice, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from config import CAPTURES_DIR


def _timestamp() -> str:
    return _dt.datetime.now().strftime("%Y%m%d_%H%M%S")


def _grab_desktop_pil(all_screens: bool = False) -> Image.Image:
    """Capture desktop as a PIL Image with resilient fallbacks on Windows."""
    # 1. Try mss (fastest, best multi-monitor support)
    try:
        with mss.mss() as sct:
            idx = 0 if all_screens else (1 if len(sct.monitors) > 1 else 0)
            raw = sct.grab(sct.monitors[idx])
            return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    except Exception:
        pass

    # 2. Fallback to Pillow ImageGrab
    try:
        return ImageGrab.grab(all_screens=all_screens).convert("RGB")
    except Exception:
        pass

    # 3. Fallback to Qt's screen grabWindow
    screen = QGuiApplication.primaryScreen()
    if screen is not None:
        pix = screen.grabWindow(0)
        if not pix.isNull():
            buf = QBuffer()
            buf.open(QIODevice.WriteOnly)
            pix.save(buf, "PNG")
            import io
            return Image.open(io.BytesIO(bytes(buf.data()))).convert("RGB")

    raise RuntimeError("All desktop screenshot methods failed.")


def capture_fullscreen() -> Path:
    """Capture the primary monitor and save as a PNG file."""
    CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
    out_path = CAPTURES_DIR / f"shot_{_timestamp()}.png"
    img = _grab_desktop_pil(all_screens=False)
    img.save(out_path, "PNG")
    return out_path


def list_audio_devices() -> list[str]:
    """Query ffmpeg DirectShow audio input devices on Windows."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return []
    try:
        proc = subprocess.run(
            [ffmpeg, "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        devices: list[str] = []
        for line in proc.stderr.splitlines():
            if "(audio)" in line:
                match = re.search(r'"([^"]+)"\s*\(audio\)', line)
                if match:
                    devices.append(match.group(1))
        return devices
    except Exception:
        return []


class SnipOverlay(QWidget):
    """Full-screen translucent overlay for dragging a screenshot region."""

    captured = Signal(str)
    cancelled = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(
            Qt.WindowStaysOnTopHint
            | Qt.FramelessWindowHint
            | Qt.Tool
        )
        self.setCursor(Qt.CrossCursor)
        self.setAttribute(Qt.WA_DeleteOnClose, True)

        # Grab full virtual desktop with resilient fallbacks
        self._pil_image = _grab_desktop_pil(all_screens=True)

        # Convert PIL image to QPixmap for display
        data = self._pil_image.tobytes("raw", "RGB")
        qimg = QImage(
            data,
            self._pil_image.width,
            self._pil_image.height,
            self._pil_image.width * 3,
            QImage.Format_RGB888,
        )
        self._pixmap = QPixmap.fromImage(qimg.copy())

        # Cover the virtual desktop geometry
        screens = QGuiApplication.screens()
        geo = QRect()
        for scr in screens:
            geo = geo.united(scr.geometry())
        self.setGeometry(geo)
        self._origin: QPoint | None = None
        self._current: QPoint | None = None

    def show_snip(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.drawPixmap(self.rect(), self._pixmap)
        # Dim the background
        painter.fillRect(self.rect(), QColor(10, 12, 18, 130))

        # Helper hint banner at top center
        hint_rect = QRect(self.width() // 2 - 210, 24, 420, 36)
        painter.setBrush(QColor(20, 22, 30, 220))
        painter.setPen(QPen(QColor(99, 102, 241, 180), 1))
        painter.drawRoundedRect(hint_rect, 10, 10)
        painter.setPen(QColor(235, 240, 255))
        painter.drawText(
            hint_rect,
            Qt.AlignCenter,
            "Drag to select area  •  Enter = Full Screen  •  Esc = Cancel",
        )

        if self._origin and self._current:
            sel = QRect(self._origin, self._current).normalized()
            if sel.width() > 2 and sel.height() > 2:
                # Reveal crisp original pixels inside selection
                scale_x = self._pixmap.width() / max(1, self.width())
                scale_y = self._pixmap.height() / max(1, self.height())
                src = QRect(
                    int(sel.x() * scale_x),
                    int(sel.y() * scale_y),
                    int(sel.width() * scale_x),
                    int(sel.height() * scale_y),
                )
                painter.drawPixmap(sel, self._pixmap, src)
                painter.setPen(QPen(QColor(56, 189, 248), 2))
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(sel)

                # Dimension badge
                badge_text = f"{src.width()} × {src.height()}"
                badge = QRect(sel.x(), max(8, sel.y() - 26), 110, 22)
                painter.setBrush(QColor(15, 23, 42, 230))
                painter.setPen(QPen(QColor(56, 189, 248), 1))
                painter.drawRoundedRect(badge, 6, 6)
                painter.setPen(QColor(240, 249, 255))
                painter.drawText(badge, Qt.AlignCenter, badge_text)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.LeftButton:
            self._origin = event.position().toPoint()
            self._current = self._origin
            self.update()
        elif event.button() == Qt.RightButton:
            self.cancelled.emit()
            self.close()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._origin is not None:
            self._current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.LeftButton and self._origin and self._current:
            sel = QRect(self._origin, self._current).normalized()
            if sel.width() < 8 or sel.height() < 8:
                # Tiny click -> save full screenshot
                self._save_crop(None)
            else:
                scale_x = self._pil_image.width / max(1, self.width())
                scale_y = self._pil_image.height / max(1, self.height())
                box = (
                    max(0, int(sel.x() * scale_x)),
                    max(0, int(sel.y() * scale_y)),
                    min(self._pil_image.width, int(sel.right() * scale_x)),
                    min(self._pil_image.height, int(sel.bottom() * scale_y)),
                )
                self._save_crop(box)

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key_Escape:
            self.cancelled.emit()
            self.close()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self._save_crop(None)

    def _save_crop(self, box: tuple[int, int, int, int] | None) -> None:
        CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
        out_path = CAPTURES_DIR / f"shot_{_timestamp()}.png"
        img = self._pil_image.crop(box) if box else self._pil_image
        img.save(out_path, "PNG")
        self.close()
        self.captured.emit(str(out_path))


class ScreenRecorder:
    """Records the Windows desktop (and optional mic audio) to MP4 using ffmpeg."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        self._output_path: Path | None = None
        self.last_error: str = ""

    @property
    def is_recording(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self, fps: int = 15, audio_device: str = "") -> Path:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("ffmpeg was not found on PATH.")
        if self.is_recording:
            raise RuntimeError("A screen recording is already in progress.")

        self.last_error = ""
        CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
        out_path = CAPTURES_DIR / f"rec_{_timestamp()}.mp4"
        self._output_path = out_path

        cmd = [
            ffmpeg,
            "-y",
            "-f", "gdigrab",
            "-framerate", str(max(5, min(fps, 30))),
            "-draw_mouse", "1",
            "-i", "desktop",
        ]
        if audio_device:
            cmd += ["-f", "dshow", "-i", f"audio={audio_device}"]

        cmd += [
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-crf", "26",
            "-pix_fmt", "yuv420p",
            # Ensure even dimensions for yuv420p
            "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
        ]
        if audio_device:
            cmd += ["-c:a", "aac", "-b:a", "128k"]

        cmd += ["-movflags", "+faststart", str(out_path)]

        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return out_path

    def stop(self) -> Path | None:
        if not self._proc:
            return None
        proc = self._proc
        out_path = self._output_path
        self._proc = None

        err_text = ""
        try:
            if proc.poll() is None and proc.stdin:
                proc.stdin.write(b"q\n")
                proc.stdin.flush()
            _, stderr_bytes = proc.communicate(timeout=8)
            err_text = (stderr_bytes or b"").decode(errors="replace")
        except Exception:
            try:
                proc.terminate()
                _, stderr_bytes = proc.communicate(timeout=3)
                err_text = (stderr_bytes or b"").decode(errors="replace")
            except Exception:
                proc.kill()

        if out_path and out_path.exists() and out_path.stat().st_size > 0:
            return out_path

        # Surface the last relevant lines of ffmpeg stderr for debugging
        lines = [ln.strip() for ln in err_text.splitlines() if ln.strip()]
        self.last_error = "\n".join(lines[-4:]) if lines else "No video frames were captured."
        return None
