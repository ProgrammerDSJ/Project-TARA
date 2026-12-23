"""Strictly read-only Windows UI Automation (UIA) accessibility tree & text reader."""

from __future__ import annotations

import time
from typing import Any

from win32_context import find_window_by_query, get_foreground_window

BROWSER_PROCESSES = {
    "chrome.exe",
    "msedge.exe",
    "brave.exe",
    "firefox.exe",
    "opera.exe",
    "vivaldi.exe",
    "browseros.exe",
    "arc.exe",
}

MEANINGFUL_TYPES = {
    "WindowControl",
    "PaneControl",
    "DocumentControl",
    "EditControl",
    "ButtonControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "ComboBoxControl",
    "TabItemControl",
    "MenuItemControl",
    "HyperlinkControl",
    "ListItemControl",
    "TreeItemControl",
    "TextControl",
    "SliderControl",
    "StatusBarControl",
    "TitleBarControl",
}

INTERACTIVE_TYPES = {
    "ButtonControl",
    "EditControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "ComboBoxControl",
    "TabItemControl",
    "MenuItemControl",
    "HyperlinkControl",
    "ListItemControl",
    "TreeItemControl",
    "SliderControl",
}


def _short_type(control_type_name: str) -> str:
    return control_type_name.removesuffix("Control")


def _safe_value(ctrl) -> str:
    try:
        vp = ctrl.GetValuePattern()
        if vp is not None:
            val = vp.Value
            if val:
                return str(val).strip()
    except Exception:
        pass
    return ""


def _resolve_target_control(uia, window_query: str = "") -> tuple[Any | None, dict[str, Any] | None]:
    win_info = find_window_by_query(window_query) if window_query.strip() else get_foreground_window()
    if not win_info:
        return None, None
    try:
        ctrl = uia.ControlFromHandle(win_info["hwnd"])
        return ctrl, win_info
    except Exception:
        return None, win_info


def extract_browser_url(hwnd: int, process_name: str = "") -> str:
    """Best-effort fast read of the address bar URL if the active window is a browser."""
    if process_name.lower() not in BROWSER_PROCESSES:
        return ""
    try:
        import uiautomation as uia

        with uia.UIAutomationInitializerInThread():
            root = uia.ControlFromHandle(hwnd)
            if not root:
                return ""
            # Chromium / Edge / Brave / Firefox expose address bar as EditControl near top
            edit = root.EditControl(searchDepth=8, Name="Address and search bar")
            if not edit.Exists(0, 0):
                edit = root.EditControl(searchDepth=7)
            if edit.Exists(0, 0):
                val = _safe_value(edit)
                if val:
                    return val[:500]
    except Exception:
        pass
    return ""


def read_ui_tree(
    window_query: str = "",
    *,
    max_depth: int = 4,
    max_elements: int = 120,
    timeout_sec: float = 2.5,
) -> dict[str, Any]:
    """Read a compact, token-efficient Windows UIA semantic tree for the target window."""
    import uiautomation as uia

    max_depth = max(1, min(max_depth, 8))
    max_elements = max(10, min(max_elements, 300))
    deadline = time.monotonic() + timeout_sec

    with uia.UIAutomationInitializerInThread():
        root, win_info = _resolve_target_control(uia, window_query)
        if not root or not win_info:
            return {
                "found": False,
                "error": f"No visible window found matching '{window_query}'." if window_query else "No active foreground window.",
                "elements": [],
                "tree_text": "",
            }

        elements: list[dict[str, Any]] = []
        lines: list[str] = []

        def _walk(ctrl, depth: int) -> None:
            if len(elements) >= max_elements or time.monotonic() > deadline:
                return
            try:
                ctype = ctrl.ControlTypeName or ""
                name = (ctrl.Name or "").strip()
                val = _safe_value(ctrl) if ctype in ("EditControl", "ComboBoxControl", "DocumentControl", "SliderControl") else ""
                rect = ctrl.BoundingRectangle
                has_box = rect is not None and rect.width() > 0 and rect.height() > 0
            except Exception:
                return

            include = False
            if depth == 0:
                include = True
            elif ctype in INTERACTIVE_TYPES and (name or val or has_box):
                include = True
            elif ctype in MEANINGFUL_TYPES and (name or val):
                include = True

            if include:
                eid = f"e{len(elements) + 1}"
                clean_name = name.replace("\n", " ")[:120]
                clean_val = val.replace("\n", " ")[:120]
                box = (
                    {"x": rect.left, "y": rect.top, "w": rect.width(), "h": rect.height()}
                    if has_box
                    else None
                )
                elements.append(
                    {
                        "id": eid,
                        "type": _short_type(ctype),
                        "name": clean_name,
                        "value": clean_val,
                        "depth": depth,
                        "bounds": box,
                    }
                )
                indent = "  " * depth
                parts = [f"{indent}[{eid}] {_short_type(ctype)}"]
                if clean_name:
                    parts.append(f'"{clean_name}"')
                if clean_val and clean_val != clean_name:
                    parts.append(f'val="{clean_val}"')
                if box and ctype in INTERACTIVE_TYPES:
                    parts.append(f"({box['x']},{box['y']},{box['w']}x{box['h']})")
                lines.append(" ".join(parts))

            if depth >= max_depth:
                return

            try:
                children = ctrl.GetChildren()
            except Exception:
                return
            for child in children:
                if len(elements) >= max_elements or time.monotonic() > deadline:
                    break
                _walk(child, depth + 1)

        _walk(root, 0)

        return {
            "found": True,
            "window": {
                "title": win_info["title"],
                "process": win_info["process"],
                "bounds": win_info["bounds"],
            },
            "element_count": len(elements),
            "truncated": len(elements) >= max_elements or time.monotonic() > deadline,
            "tree_text": "\n".join(lines),
            "elements": elements,
        }


def extract_visible_text(
    window_query: str = "",
    *,
    max_chars: int = 6000,
    max_depth: int = 8,
    timeout_sec: float = 3.0,
) -> dict[str, Any]:
    """Extract readable visible text from a window via Windows UIA (zero screenshots/OCR)."""
    import uiautomation as uia

    max_chars = max(500, min(max_chars, 20000))
    deadline = time.monotonic() + timeout_sec

    with uia.UIAutomationInitializerInThread():
        root, win_info = _resolve_target_control(uia, window_query)
        if not root or not win_info:
            return {
                "found": False,
                "error": f"No visible window found matching '{window_query}'." if window_query else "No active foreground window.",
                "text": "",
            }

        chunks: list[str] = []
        seen: set[str] = set()
        total_len = 0

        def _add(txt: str) -> None:
            nonlocal total_len
            clean = " ".join(txt.split()).strip()
            if not clean or len(clean) < 2 or clean in seen:
                return
            seen.add(clean)
            chunks.append(clean)
            total_len += len(clean) + 1

        def _walk(ctrl, depth: int) -> None:
            if total_len >= max_chars or time.monotonic() > deadline:
                return
            try:
                ctype = ctrl.ControlTypeName or ""
                name = (ctrl.Name or "").strip()
            except Exception:
                return

            if ctype in (
                "TextControl",
                "DocumentControl",
                "EditControl",
                "HyperlinkControl",
                "ListItemControl",
                "TabItemControl",
                "ButtonControl",
                "TreeItemControl",
            ):
                if name:
                    _add(name)
                if ctype in ("EditControl", "DocumentControl"):
                    val = _safe_value(ctrl)
                    if val:
                        _add(val)

            if depth >= max_depth:
                return
            try:
                children = ctrl.GetChildren()
            except Exception:
                return
            for child in children:
                if total_len >= max_chars or time.monotonic() > deadline:
                    break
                _walk(child, depth + 1)

        _walk(root, 0)
        joined = "\n".join(chunks)[:max_chars]
        return {
            "found": True,
            "window": {
                "title": win_info["title"],
                "process": win_info["process"],
            },
            "char_count": len(joined),
            "text": joined,
        }
