"""Automated & live desktop tests for Project TARA Screen MCP (`tara-screen`)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

_SCREEN_DIR = Path(__file__).resolve().parents[1]
if str(_SCREEN_DIR) not in sys.path:
    sys.path.insert(0, str(_SCREEN_DIR))

import server


def test_mcp_registers_five_read_only_tools() -> None:
    tools = sorted(t.name for t in server.mcp._tool_manager.list_tools())
    assert tools == [
        "screen_capture",
        "screen_extract_text",
        "screen_get_clipboard",
        "screen_get_context",
        "screen_read_ui_tree",
    ]


def test_screen_get_context_returns_monitors_and_windows() -> None:
    data = json.loads(server.screen_get_context(include_url=True, max_windows=15))
    assert "monitors" in data and len(data["monitors"]) >= 1
    assert "open_windows" in data and isinstance(data["open_windows"], list)


def test_screen_read_ui_tree_handles_missing_window_cleanly() -> None:
    data = json.loads(server.screen_read_ui_tree(window_query="__nonexistent_window_xyz_999__"))
    assert data["found"] is False
    assert "error" in data


def test_screen_get_clipboard_safe() -> None:
    data = json.loads(server.screen_get_clipboard())
    assert data["kind"] in ("text", "image", "files", "empty")


def test_win32_and_uia_on_real_window() -> None:
    """Spawn a real Qt window and verify Win32 enumeration + UIA tree + text extraction."""
    from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

    app = QApplication.instance() or QApplication([])
    win = QWidget()
    win.setWindowTitle("TARA_UIA_TEST_WINDOW")
    win.resize(360, 200)
    lay = QVBoxLayout(win)
    lay.addWidget(QLabel("Hello from TARA Screen Awareness"))
    edit = QLineEdit("Sample search text")
    lay.addWidget(edit)
    btn = QPushButton("Play Track")
    lay.addWidget(btn)
    win.show()
    app.processEvents()

    try:
        ctx = json.loads(server.screen_get_context(include_url=False, max_windows=30))
        titles = [w["title"] for w in ctx["open_windows"]]
        assert "TARA_UIA_TEST_WINDOW" in titles

        tree = json.loads(
            server.screen_read_ui_tree(window_query="TARA_UIA_TEST_WINDOW", max_depth=5, max_elements=50)
        )
        assert tree["found"] is True
        assert tree["element_count"] >= 3
        assert "Play Track" in tree["tree"]

        txt = json.loads(
            server.screen_extract_text(window_query="TARA_UIA_TEST_WINDOW", max_chars=2000)
        )
        assert txt["found"] is True
        assert "Hello from TARA Screen Awareness" in txt["text"]
    finally:
        win.close()
        app.processEvents()


def test_tara_own_windows_are_excluded_from_screen_context() -> None:
    """Ensure Project TARA's own overlay windows are never returned as the target screen."""
    from PySide6.QtWidgets import QApplication, QWidget

    app = QApplication.instance() or QApplication([])
    tara_win = QWidget()
    tara_win.setWindowTitle("Project TARA")
    tara_win.resize(400, 300)
    tara_win.show()
    app.processEvents()

    try:
        ctx = json.loads(server.screen_get_context(include_url=False, max_windows=30))
        titles = [w["title"] for w in ctx["open_windows"]]
        assert "Project TARA" not in titles
        if ctx["active_window"]:
            assert ctx["active_window"]["title"] != "Project TARA"
    finally:
        tara_win.close()
        app.processEvents()
