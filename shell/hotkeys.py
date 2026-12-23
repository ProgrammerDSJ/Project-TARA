"""Windows global hotkey manager using Win32 RegisterHotKey."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Callable

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000

VK_SPACE = 0x20
VK_S = 0x53
VK_R = 0x52
VK_D = 0x44

user32 = ctypes.windll.user32


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


class GlobalHotkeyManager(QAbstractNativeEventFilter, QObject):
    """Registers system-wide Windows hotkeys and emits Qt signals."""

    hotkey_triggered = Signal(int)

    HOTKEY_TOGGLE_DRAWER = 1001
    HOTKEY_SNIP_SCREEN = 1002
    HOTKEY_TOGGLE_RECORD = 1003
    HOTKEY_TOGGLE_DICTATE = 1004

    def __init__(self, parent: QObject | None = None) -> None:
        QAbstractNativeEventFilter.__init__(self)
        QObject.__init__(self, parent)
        self._registered_ids: list[int] = []
        self._callbacks: dict[int, Callable[[], None]] = {}
        self.hotkey_triggered.connect(self._dispatch)

    def register_defaults(
        self,
        on_toggle_drawer: Callable[[], None],
        on_snip: Callable[[], None],
        on_toggle_record: Callable[[], None],
        on_toggle_dictate: Callable[[], None] | None = None,
    ) -> dict[str, bool]:
        mods = MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT
        results = {
            "Ctrl+Shift+Space": self._register(
                self.HOTKEY_TOGGLE_DRAWER, mods, VK_SPACE, on_toggle_drawer
            ),
            "Ctrl+Shift+S": self._register(
                self.HOTKEY_SNIP_SCREEN, mods, VK_S, on_snip
            ),
            "Ctrl+Shift+R": self._register(
                self.HOTKEY_TOGGLE_RECORD, mods, VK_R, on_toggle_record
            ),
        }
        if on_toggle_dictate is not None:
            results["Ctrl+Shift+D"] = self._register(
                self.HOTKEY_TOGGLE_DICTATE, mods, VK_D, on_toggle_dictate
            )
        return results

    def _register(
        self,
        hotkey_id: int,
        modifiers: int,
        vk: int,
        callback: Callable[[], None],
    ) -> bool:
        ok = bool(user32.RegisterHotKey(None, hotkey_id, modifiers, vk))
        if ok:
            self._registered_ids.append(hotkey_id)
            self._callbacks[hotkey_id] = callback
        return ok

    def unregister_all(self) -> None:
        for hid in self._registered_ids:
            try:
                user32.UnregisterHotKey(None, hid)
            except Exception:
                pass
        self._registered_ids.clear()
        self._callbacks.clear()

    def _dispatch(self, hotkey_id: int) -> None:
        cb = self._callbacks.get(hotkey_id)
        if cb:
            cb()

    def nativeEventFilter(self, event_type, message):  # type: ignore[override]
        if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = _MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                self.hotkey_triggered.emit(int(msg.wParam))
                return True, 0
        return False, 0
