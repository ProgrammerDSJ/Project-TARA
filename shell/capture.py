"""Self-hiding screen capture (WDA_EXCLUDEFROMCAPTURE), hover-to-snap window/region snip & recording."""

from __future__ import annotations

import ctypes
import datetime as _dt
import io
import os
import re
import shutil
import subprocess
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

import mss
from PIL import Image, ImageGrab
from PySide6.QtCore import QBuffer, QIODevice, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from config import CAPTURES_DIR

user32 = ctypes.windll.user32
dwmapi = getattr(ctypes.windll, "dwmapi", None)

WDA_EXCLUDEFROMCAPTURE = 0x00000011
DWMWA_CLOAKED = 14
DWMWA_EXTENDED_FRAME_BOUNDS = 9
SW_RESTORE = 9

TARA_WINDOW_TITLES = {
    "Project TARA",
    "Project TARA Orb",
    "Project TARA Recording",
    "Project TARA Snip",
}


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


def _timestamp() -> str:
    return _dt.datetime.now().strftime("%Y%m%d_%H%M%S")


def exclude_window_from_capture(widget: QWidget) -> bool:
    """Apply Windows WDA_EXCLUDEFROMCAPTURE so TARA stays visible to you but invisible to captures."""
    try:
        hwnd = int(widget.winId())
        if not hwnd:
            return False
        return bool(user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd), wintypes.DWORD(WDA_EXCLUDEFROMCAPTURE)))
    except Exception:
        return False


def _is_cloaked(hwnd: int) -> bool:
    if dwmapi is None:
        return False
    cloaked = ctypes.c_int(0)
    res = dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        wintypes.DWORD(DWMWA_CLOAKED),
        ctypes.byref(cloaked),
        ctypes.sizeof(cloaked),
    )
    return res == 0 and cloaked.value != 0


def _get_window_rect(hwnd: int) -> tuple[int, int, int, int]:
    """Return crisp physical window bounds (preferring DWM extended frame bounds to avoid shadow margins)."""
    rect = _RECT()
    if dwmapi is not None:
        res = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(DWMWA_EXTENDED_FRAME_BOUNDS),
            ctypes.byref(rect),
            ctypes.sizeof(rect),
        )
        if res == 0 and (rect.right - rect.left) > 40 and (rect.bottom - rect.top) > 40:
            return rect.left, rect.top, rect.right, rect.bottom
    user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def list_capturable_windows(limit: int = 20, *, include_minimized: bool = False) -> list[dict[str, Any]]:
    """List open top-level application windows in Z-order, strictly excluding TARA herself."""
    my_pid = os.getpid()
    results: list[dict[str, Any]] = []

    try:
        import psutil
    except ImportError:
        psutil = None

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd: int, _lparam: int) -> bool:
        h = int(hwnd or 0)
        if not h or not user32.IsWindowVisible(h) or _is_cloaked(h):
            return True

        minimized = bool(user32.IsIconic(h))
        if minimized and not include_minimized:
            return True

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if int(pid.value) == my_pid:
            return True

        ln = user32.GetWindowTextLengthW(h)
        if ln <= 0:
            return True
        buf = ctypes.create_unicode_buffer(ln + 1)
        user32.GetWindowTextW(h, buf, ln + 1)
        title = buf.value.strip()
        if not title or title in TARA_WINDOW_TITLES or title in ("Program Manager", "Windows Input Experience"):
            return True

        left, top, right, bottom = _get_window_rect(h)
        w, ht = right - left, bottom - top
        if not minimized and (w < 80 or ht < 60):
            return True

        proc_name = ""
        if psutil is not None:
            try:
                proc_name = psutil.Process(int(pid.value)).name()
            except Exception:
                pass

        results.append(
            {
                "hwnd": h,
                "title": title,
                "process": proc_name,
                "minimized": minimized,
                "left": left,
                "top": top,
                "right": right,
                "bottom": bottom,
                "width": w,
                "height": ht,
            }
        )
        return len(results) < limit

    user32.EnumWindows(_cb, 0)
    return results


def _grab_desktop_pil(all_screens: bool = False) -> tuple[Image.Image, dict[str, int]]:
    """Capture desktop as a PIL Image + virtual desktop origin/size metadata."""
    try:
        with mss.MSS() as sct:
            idx = 0 if all_screens else (1 if len(sct.monitors) > 1 else 0)
            mon = sct.monitors[idx]
            raw = sct.grab(mon)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            return img, dict(mon)
    except Exception:
        pass

    try:
        img = ImageGrab.grab(all_screens=all_screens).convert("RGB")
        return img, {"left": 0, "top": 0, "width": img.width, "height": img.height}
    except Exception:
        pass

    screen = QGuiApplication.primaryScreen()
    if screen is not None:
        pix = screen.grabWindow(0)
        if not pix.isNull():
            buf = QBuffer()
            buf.open(QIODevice.WriteOnly)
            pix.save(buf, "PNG")
            img = Image.open(io.BytesIO(bytes(buf.data()))).convert("RGB")
            return img, {"left": 0, "top": 0, "width": img.width, "height": img.height}

    raise RuntimeError("All desktop screenshot methods failed.")


def capture_fullscreen() -> Path:
    """Capture the primary monitor cleanly (TARA is automatically excluded via WDA_EXCLUDEFROMCAPTURE)."""
    CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
    out_path = CAPTURES_DIR / f"shot_{_timestamp()}.png"
    img, _ = _grab_desktop_pil(all_screens=False)
    img.save(out_path, "PNG")
    return out_path


def capture_window_hwnd(hwnd: int) -> Path:
    """Bring the chosen window to view (if minimized/behind) and capture its exact bounds cleanly."""
    CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.18)
    try:
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.12)
    except Exception:
        pass

    left, top, right, bottom = _get_window_rect(hwnd)
    img, vmon = _grab_desktop_pil(all_screens=True)

    # Map physical screen coordinates into the virtual desktop image
    x1 = max(0, left - vmon["left"])
    y1 = max(0, top - vmon["top"])
    x2 = min(img.width, right - vmon["left"])
    y2 = min(img.height, bottom - vmon["top"])

    out_path = CAPTURES_DIR / f"win_{_timestamp()}.png"
    cropped = img.crop((x1, y1, x2, y2)) if (x2 - x1 > 20 and y2 - y1 > 20) else img
    cropped.save(out_path, "PNG")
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
    """Smart full-screen snip overlay: hover & click to snap any window, or drag a custom region."""

    captured = Signal(str)
    cancelled = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Project TARA Snip")
        self.setWindowFlags(
            Qt.WindowStaysOnTopHint
            | Qt.FramelessWindowHint
            | Qt.Tool
        )
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_DeleteOnClose, True)

        # Snapshot open non-TARA windows BEFORE showing overlay
        self._windows = list_capturable_windows(limit=25, include_minimized=False)
        self._pil_image, self._vmon = _grab_desktop_pil(all_screens=True)

        data = self._pil_image.tobytes("raw", "RGB")
        qimg = QImage(
            data,
            self._pil_image.width,
            self._pil_image.height,
            self._pil_image.width * 3,
            QImage.Format_RGB888,
        )
        self._pixmap = QPixmap.fromImage(qimg.copy())

        screens = QGuiApplication.screens()
        geo = QRect()
        for scr in screens:
            geo = geo.united(scr.geometry())
        self.setGeometry(geo)

        self._origin: QPoint | None = None
        self._current: QPoint | None = None
        self._hovered_win: dict[str, Any] | None = None
        self._hovered_widget_rect: QRect | None = None

    def show_snip(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def _window_to_widget_rect(self, win: dict[str, Any]) -> QRect:
        sx = self.width() / max(1, self._pil_image.width)
        sy = self.height() / max(1, self._pil_image.height)
        x1 = int((win["left"] - self._vmon["left"]) * sx)
        y1 = int((win["top"] - self._vmon["top"]) * sy)
        x2 = int((win["right"] - self._vmon["left"]) * sx)
        y2 = int((win["bottom"] - self._vmon["top"]) * sy)
        return QRect(x1, y1, max(1, x2 - x1), max(1, y2 - y1)).intersected(self.rect())

    def _update_hover(self, pos: QPoint) -> None:
        sx = self._pil_image.width / max(1, self.width())
        sy = self._pil_image.height / max(1, self.height())
        px = int(pos.x() * sx) + self._vmon["left"]
        py = int(pos.y() * sy) + self._vmon["top"]

        found = None
        for w in self._windows:
            if w["left"] <= px <= w["right"] and w["top"] <= py <= w["bottom"]:
                found = w
                break
        self._hovered_win = found
        self._hovered_widget_rect = self._window_to_widget_rect(found) if found else None

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.drawPixmap(self.rect(), self._pixmap)
        painter.fillRect(self.rect(), QColor(12, 12, 14, 138))

        is_dragging = (
            self._origin is not None
            and self._current is not None
            and (self._current - self._origin).manhattanLength() >= 8
        )

        if is_dragging and self._origin and self._current:
            sel = QRect(self._origin, self._current).normalized()
            self._draw_reveal(painter, sel, QColor(56, 189, 248), label="")
        elif self._hovered_win and self._hovered_widget_rect:
            title = self._hovered_win["title"]
            short = title if len(title) <= 44 else title[:41] + "…"
            self._draw_reveal(
                painter,
                self._hovered_widget_rect,
                QColor(243, 176, 130),
                label=f"Click to snap: {short}",
            )

        # Clean dark top hint bar
        hint_w = min(560, self.width() - 32)
        hint_rect = QRect((self.width() - hint_w) // 2, 20, hint_w, 34)
        painter.setBrush(QColor(20, 20, 22, 232))
        painter.setPen(QPen(QColor(243, 176, 130, 140), 1))
        painter.drawRoundedRect(hint_rect, 10, 10)
        painter.setPen(QColor(244, 244, 245))
        painter.drawText(
            hint_rect,
            Qt.AlignCenter,
            "Hover & Click = Snap Window  •  Drag = Custom Area  •  Enter = Full Screen  •  Esc = Cancel",
        )

    def _draw_reveal(self, painter: QPainter, sel: QRect, accent: QColor, label: str) -> None:
        if sel.width() <= 2 or sel.height() <= 2:
            return
        scale_x = self._pixmap.width() / max(1, self.width())
        scale_y = self._pixmap.height() / max(1, self.height())
        src = QRect(
            int(sel.x() * scale_x),
            int(sel.y() * scale_y),
            int(sel.width() * scale_x),
            int(sel.height() * scale_y),
        )
        painter.drawPixmap(sel, self._pixmap, src)
        painter.setPen(QPen(accent, 2))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(sel)

        badge_text = f"{label} ({src.width()} × {src.height()})" if label else f"{src.width()} × {src.height()}"
        badge_w = max(115, min(460, len(badge_text) * 7 + 22))
        badge_y = sel.y() - 28 if sel.y() > 64 else sel.y() + 8
        badge_x = min(max(8, sel.x()), max(8, self.width() - badge_w - 8))
        badge = QRect(badge_x, badge_y, badge_w, 24)
        painter.setBrush(QColor(20, 20, 22, 236))
        painter.setPen(QPen(accent, 1))
        painter.drawRoundedRect(badge, 6, 6)
        painter.setPen(QColor(244, 244, 245))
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
        pos = event.position().toPoint()
        if self._origin is not None:
            self._current = pos
        else:
            self._update_hover(pos)
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.LeftButton and self._origin and self._current:
            sel = QRect(self._origin, self._current).normalized()
            if sel.width() < 8 or sel.height() < 8:
                # Single click -> snap hovered window cleanly (or full screen if empty desktop)
                if self._hovered_win:
                    box = (
                        max(0, self._hovered_win["left"] - self._vmon["left"]),
                        max(0, self._hovered_win["top"] - self._vmon["top"]),
                        min(self._pil_image.width, self._hovered_win["right"] - self._vmon["left"]),
                        min(self._pil_image.height, self._hovered_win["bottom"] - self._vmon["top"]),
                    )
                    self._save_crop(box)
                else:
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

        lines = [ln.strip() for ln in err_text.splitlines() if ln.strip()]
        self.last_error = "\n".join(lines[-4:]) if lines else "No video frames were captured."
        return None
