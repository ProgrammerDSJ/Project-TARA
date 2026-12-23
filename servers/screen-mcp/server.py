"""Project TARA — Strictly Read-Only Screen & Window Awareness MCP Server (`tara-screen`)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer

from uia_reader import extract_browser_url, extract_visible_text, read_ui_tree
from win32_context import (
    capture_screen_png,
    get_foreground_window,
    get_monitors_info,
    list_visible_windows,
    read_clipboard_safe,
)

mcp = MCPServer(
    "tara-screen",
    instructions=(
        "Strictly read-only Windows screen and window awareness layer for Project TARA. "
        "Prefer fast text-based tools (screen_get_context, screen_read_ui_tree, screen_extract_text) "
        "before taking screenshots with screen_capture. This server performs ZERO clicks or modifications."
    ),
)


@mcp.tool()
def screen_get_context(include_url: bool = True, max_windows: int = 20) -> str:
    """Get instant read-only awareness of what is currently on screen (~10ms).

    Returns the active foreground window (title, process, bounds, browser URL if applicable),
    the list of all visible open windows, and connected monitors.
    """
    fg = get_foreground_window()
    if fg and include_url:
        url = extract_browser_url(fg["hwnd"], fg.get("process", ""))
        if url:
            fg["url"] = url

    windows = list_visible_windows(limit=max(5, min(max_windows, 50)))
    monitors = get_monitors_info()
    return json.dumps(
        {
            "active_window": fg,
            "open_windows": [
                {
                    "title": w["title"],
                    "process": w["process"],
                    "is_active": w.get("is_active", False),
                    "minimized": w["minimized"],
                    "bounds": w["bounds"],
                }
                for w in windows
            ],
            "monitors": monitors,
        },
        ensure_ascii=False,
        indent=2,
    )


@mcp.tool()
def screen_read_ui_tree(
    window_query: str = "",
    max_depth: int = 4,
    max_elements: int = 120,
) -> str:
    """Read the Windows UI Automation (UIA) semantic accessibility tree of a window.

    Returns compact text with buttons, inputs, tabs, labels, values, and coordinates —
    fast (~50-150ms) and far cheaper than taking a screenshot.

    Args:
        window_query: Optional substring of a window title or app name (e.g. 'Chrome', 'Obsidian', 'Spotify'). Blank = active window.
        max_depth: How deep into the UI hierarchy to inspect (default 4, max 8).
        max_elements: Max UI elements to return (default 120, max 300).
    """
    res = read_ui_tree(window_query, max_depth=max_depth, max_elements=max_elements)
    # Keep MCP output compact by returning tree_text + metadata (not redundant raw array unless needed)
    compact = {
        "found": res.get("found"),
        "window": res.get("window"),
        "element_count": res.get("element_count", 0),
        "truncated": res.get("truncated", False),
        "tree": res.get("tree_text", ""),
    }
    if res.get("error"):
        compact["error"] = res["error"]
    return json.dumps(compact, ensure_ascii=False, indent=2)


@mcp.tool()
def screen_extract_text(window_query: str = "", max_chars: int = 6000) -> str:
    """Extract all readable visible text from the active (or specified) window via Windows UIA.

    Great for quickly reading docs, terminal errors, articles, chats, or notes on screen
    without screenshots or OCR.

    Args:
        window_query: Optional window title or process name substring. Blank = active window.
        max_chars: Max characters to return (default 6000).
    """
    res = extract_visible_text(window_query, max_chars=max_chars)
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def screen_capture(target: str = "active", window_query: str = "") -> str:
    """Capture an on-demand PNG screenshot when visual layout/images actually matter.

    Args:
        target: 'active' (focused window, cropped), 'window' (match window_query), or 'fullscreen'.
        window_query: Window title or app substring when target='window'.
    """
    res = capture_screen_png(target=target, window_query=window_query)
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def screen_get_clipboard() -> str:
    """Inspect what is currently on the Windows clipboard (text, copied image saved to PNG, or file paths)."""
    res = read_clipboard_safe()
    return json.dumps(res, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    mcp.run()
