"""Fast, strictly read-only Win32 window inspection, monitor info, capture, and clipboard."""

from __future__ import annotations

import ctypes
import datetime as _dt
from ctypes import wintypes
from pathlib import Path
from typing import Any

import mss
import psutil
from PIL import Image, ImageGrab

TARA_CAPTURES_DIR = Path.home() / ".tara" / "captures"

user32 = ctypes.windll.user32
shcore = getattr(ctypes.windll, "shcore", None)

# Ensure Per-Monitor DPI Awareness so window bounds match physical pixels cleanly
try:
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
except Exception:
    try:
        if shcore is not None:
            shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass

DWMWA_CLOAKED = 14
DWMWA_EXTENDED_FRAME_BOUNDS = 9
dwmapi = getattr(ctypes.windll, "dwmapi", None)

IGNORED_TITLES = {
    "Program Manager",
    "Windows Input Experience",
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


def _window_info(hwnd: int) -> dict[str, Any] | None:
    if not hwnd or not user32.IsWindowVisible(hwnd):
        return None
    if _is_cloaked(hwnd):
        return None

    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return None
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    title = buf.value.strip()
    if not title or title in IGNORED_TITLES:
        return None

    rect = _RECT()
    used_dwm = False
    if dwmapi is not None:
        res = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(DWMWA_EXTENDED_FRAME_BOUNDS),
            ctypes.byref(rect),
            ctypes.sizeof(rect),
        )
        if res == 0 and (rect.right - rect.left) > 40 and (rect.bottom - rect.top) > 40:
            used_dwm = True
    if not used_dwm:
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w = rect.right - rect.left
    h = rect.bottom - rect.top
    minimized = bool(user32.IsIconic(hwnd))
    if not minimized and (w < 60 or h < 40):
        return None

    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proc_name = ""
    try:
        proc_name = psutil.Process(pid.value).name()
    except Exception:
        pass

    return {
        "hwnd": int(hwnd),
        "title": title,
        "process": proc_name,
        "pid": int(pid.value),
        "minimized": minimized,
        "bounds": {"x": rect.left, "y": rect.top, "w": w, "h": h},
    }


def get_foreground_window() -> dict[str, Any] | None:
    """Return metadata for the currently active app window (automatically skipping TARA herself)."""
    hwnd = int(user32.GetForegroundWindow() or 0)
    info = _window_info(hwnd)
    if info is not None:
        return info
    # If TARA's overlay/orb is currently focused, return the top non-minimized app directly behind her
    for win in list_visible_windows(limit=15):
        if not win.get("minimized"):
            return win
    return None


def list_visible_windows(limit: int = 25) -> list[dict[str, Any]]:
    """Enumerate visible top-level application windows in Z-order (excluding TARA)."""
    results: list[dict[str, Any]] = []
    fg_hwnd = int(user32.GetForegroundWindow() or 0)

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _enum_cb(hwnd: int, _lparam: int) -> bool:
        h = int(hwnd or 0)
        info = _window_info(h)
        if info:
            info["is_active"] = info["hwnd"] == fg_hwnd
            results.append(info)
        return len(results) < limit

    user32.EnumWindows(_enum_cb, 0)
    # If foreground was TARA (filtered out), mark the top non-minimized app behind her as active
    if results and not any(w["is_active"] for w in results):
        for w in results:
            if not w["minimized"]:
                w["is_active"] = True
                break
    return results


def find_window_by_query(query: str) -> dict[str, Any] | None:
    """Find the top visible window matching a title or process name substring."""
    q = query.strip().lower()
    if not q:
        return get_foreground_window()
    windows = list_visible_windows(limit=50)
    for w in windows:
        if q in w["title"].lower() or q in w["process"].lower():
            return w
    return None


def get_monitors_info() -> list[dict[str, Any]]:
    with mss.MSS() as sct:
        mons = []
        for idx, m in enumerate(sct.monitors[1:], start=1):
            mons.append(
                {
                    "id": idx,
                    "primary": idx == 1,
                    "left": m["left"],
                    "top": m["top"],
                    "width": m["width"],
                    "height": m["height"],
                }
            )
        return mons


def capture_screen_png(
    target: str = "active",
    window_query: str = "",
    output_dir: Path | None = None,
) -> dict[str, Any]:
    """Capture active window, queried window, or full screen to a PNG file."""
    out_dir = output_dir or TARA_CAPTURES_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"screen_{ts}.png"

    win_info: dict[str, Any] | None = None
    region: dict[str, int] | None = None

    if target == "window" and window_query.strip():
        win_info = find_window_by_query(window_query)
    elif target == "active":
        win_info = find_window_by_query(window_query) if window_query.strip() else get_foreground_window()

    if win_info and not win_info.get("minimized"):
        b = win_info["bounds"]
        if b["w"] > 40 and b["h"] > 40:
            region = {"left": b["x"], "top": b["y"], "width": b["w"], "height": b["h"]}

    img: Image.Image | None = None
    try:
        with mss.MSS() as sct:
            if region:
                # Clamp region inside virtual desktop bounds
                vd = sct.monitors[0]
                left = max(vd["left"], region["left"])
                top = max(vd["top"], region["top"])
                right = min(vd["left"] + vd["width"], region["left"] + region["width"])
                bottom = min(vd["top"] + vd["height"], region["top"] + region["height"])
                if right - left > 20 and bottom - top > 20:
                    raw = sct.grab({"left": left, "top": top, "width": right - left, "height": bottom - top})
                else:
                    raw = sct.grab(sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0])
            else:
                raw = sct.grab(sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0])
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    except Exception:
        bbox = (
            (region["left"], region["top"], region["left"] + region["width"], region["top"] + region["height"])
            if region
            else None
        )
        img = ImageGrab.grab(bbox=bbox, all_screens=True).convert("RGB")

    img.save(out_path, "PNG")
    return {
        "file_path": str(out_path),
        "width": img.width,
        "height": img.height,
        "target": target,
        "window_title": win_info["title"] if win_info else "Full Screen",
        "process": win_info["process"] if win_info else "",
    }


def read_clipboard_safe(output_dir: Path | None = None) -> dict[str, Any]:
    """Read current Windows clipboard text or image without modifying it."""
    # 1. Check for image on clipboard first
    try:
        clip = ImageGrab.grabclipboard()
        if isinstance(clip, Image.Image):
            out_dir = output_dir or TARA_CAPTURES_DIR
            out_dir.mkdir(parents=True, exist_ok=True)
            ts = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
            img_path = out_dir / f"clip_{ts}.png"
            clip.convert("RGB").save(img_path, "PNG")
            return {
                "kind": "image",
                "file_path": str(img_path),
                "width": clip.width,
                "height": clip.height,
            }
        if isinstance(clip, list) and clip:
            return {"kind": "files", "files": [str(f) for f in clip[:20]]}
    except Exception:
        pass

    # 2. Check Unicode text via Win32 clipboard API
    CF_UNICODETEXT = 13
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    user32.GetClipboardData.restype = wintypes.HGLOBAL

    if not user32.OpenClipboard(None):
        return {"kind": "empty", "text": ""}
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return {"kind": "empty", "text": ""}
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return {"kind": "empty", "text": ""}
        try:
            text = ctypes.wstring_at(ptr)
            return {
                "kind": "text",
                "length": len(text),
                "text": text[:4000],
                "truncated": len(text) > 4000,
            }
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()
