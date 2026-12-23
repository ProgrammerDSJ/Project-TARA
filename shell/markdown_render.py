"""Clean Markdown-to-HTML multi-turn thread renderer with width wrapping & per-snippet Copy links."""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any

_FENCE_RE = re.compile(r"```([a-zA-Z0-9_+-]*)\n(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_ITALIC_RE = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


def _format_inline(text: str) -> str:
    placeholders: list[str] = []

    def _stash_code(m: re.Match) -> str:
        idx = len(placeholders)
        code_html = (
            "<code style='background-color:#1E2230; color:#C7D2FE; "
            "font-family:Cascadia Code,Consolas,monospace; font-size:12px; "
            "padding:1px 4px; border-radius:4px;'>"
            f"{html.escape(m.group(1))}</code>"
        )
        placeholders.append(code_html)
        return f"\x00CODE{idx}\x00"

    escaped = _INLINE_CODE_RE.sub(_stash_code, text)
    escaped = html.escape(escaped)
    escaped = _LINK_RE.sub(
        lambda m: f"<a href='{m.group(2)}' style='color:#93C5FD; text-decoration:none;'>{m.group(1)}</a>",
        escaped,
    )
    escaped = _BOLD_RE.sub(r"<b style='color:#F8FAFC;'>\1</b>", escaped)
    escaped = _ITALIC_RE.sub(r"<i>\1</i>", escaped)

    for idx, code_html in enumerate(placeholders):
        escaped = escaped.replace(f"\x00CODE{idx}\x00", code_html)
    return escaped


def _render_prose_block(text: str) -> str:
    lines = text.splitlines()
    out: list[str] = []
    in_ul = False
    in_ol = False

    def _close_lists() -> None:
        nonlocal in_ul, in_ol
        if in_ul:
            out.append("</ul>")
            in_ul = False
        if in_ol:
            out.append("</ol>")
            in_ol = False

    for raw in lines:
        stripped = raw.rstrip().strip()
        if not stripped:
            _close_lists()
            continue

        hm = re.match(r"^(#{1,4})\s+(.+)$", stripped)
        if hm:
            _close_lists()
            lvl = len(hm.group(1))
            size = {1: 16, 2: 14.5, 3: 13.5, 4: 13}[lvl]
            out.append(
                f"<div style='color:#F8FAFC; font-size:{size}px; font-weight:700; "
                f"margin:8px 0 4px 0;'>{_format_inline(hm.group(2))}</div>"
            )
            continue

        um = re.match(r"^[-*•]\s+(.+)$", stripped)
        if um:
            if in_ol:
                out.append("</ol>")
                in_ol = False
            if not in_ul:
                out.append("<ul style='margin:4px 0 6px 16px; padding:0;'>")
                in_ul = True
            out.append(f"<li style='margin:2px 0;'>{_format_inline(um.group(1))}</li>")
            continue

        om = re.match(r"^\d+\.\s+(.+)$", stripped)
        if om:
            if in_ul:
                out.append("</ul>")
                in_ul = False
            if not in_ol:
                out.append("<ol style='margin:4px 0 6px 18px; padding:0;'>")
                in_ol = True
            out.append(f"<li style='margin:2px 0;'>{_format_inline(om.group(1))}</li>")
            continue

        if stripped.startswith(">"):
            _close_lists()
            quote_text = stripped.lstrip(">").strip()
            out.append(
                "<div style='border-left:2px solid #6366F1; padding-left:8px; "
                f"margin:4px 0; color:#94A3B8;'>{_format_inline(quote_text)}</div>"
            )
            continue

        _close_lists()
        out.append(f"<div style='margin:3px 0; line-height:1.45;'>{_format_inline(stripped)}</div>")

    _close_lists()
    return "".join(out)


def render_activity_html(
    thinking_notes: list[str],
    tool_steps: list[dict],
) -> str:
    if not thinking_notes and not tool_steps:
        return ""

    rows: list[str] = []
    for note in thinking_notes:
        rows.append(
            "<div style='color:#94A3B8; font-size:11.5px; margin:2px 0;'>"
            f"<span style='color:#818CF8;'>✦</span> {html.escape(note)}</div>"
        )

    for step in tool_steps:
        done = step.get("state") == "DONE"
        icon = "<span style='color:#4ADE80;'>✓</span>" if done else "<span style='color:#60A5FA;'>⟳</span>"
        name = html.escape(str(step.get("tool_name", "tool")))
        summary = html.escape(str(step.get("summary", "")))
        dur = float(step.get("duration", 0.0) or 0.0)
        dur_str = f" <span style='color:#64748B;'>({dur:.1f}s)</span>" if done and dur > 0 else ""
        arg_str = f" <span style='color:#94A3B8;'>· {summary}</span>" if summary else ""
        rows.append(
            "<div style='font-size:11.5px; margin:2px 0; color:#CBD5E1;'>"
            f"{icon} <span style='color:#C7D2FE; font-family:Cascadia Code,Consolas,monospace;'>{name}</span>"
            f"{arg_str}{dur_str}</div>"
        )

    return (
        "<div style='background-color:#151822; border:1px solid #262B3A; "
        "border-radius:8px; padding:6px 9px; margin-bottom:6px;'>"
        + "".join(rows)
        + "</div>"
    )


def _render_md_segment(
    md_text: str,
    code_blocks: list[str],
    thinking_notes: list[str] | None = None,
    tool_steps: list[dict] | None = None,
) -> str:
    parts: list[str] = []
    activity = render_activity_html(thinking_notes or [], tool_steps or [])
    if activity:
        parts.append(activity)

    pos = 0
    for m in _FENCE_RE.finditer(md_text):
        before = md_text[pos : m.start()]
        if before.strip():
            parts.append(_render_prose_block(before))

        lang = (m.group(1) or "snippet").strip()
        code = m.group(2)
        if code.endswith("\n"):
            code = code[:-1]
        idx = len(code_blocks)
        code_blocks.append(code)

        escaped_code = html.escape(code).replace("\n", "<br>")
        parts.append(
            "<table width='100%' cellspacing='0' cellpadding='0' "
            "style='background-color:#0B0D13; border:1px solid #282E40; "
            "border-radius:8px; margin:7px 0;'>"
            "<tr>"
            "<td style='background-color:#141824; padding:4px 9px; "
            "border-bottom:1px solid #232838; font-size:11px; color:#94A3B8;'>"
            f"{html.escape(lang)}</td>"
            "<td align='right' style='background-color:#141824; padding:4px 9px; "
            "border-bottom:1px solid #232838; font-size:11px;'>"
            f"<a href='copy://snippet/{idx}' style='color:#A5B4FC; text-decoration:none; "
            "font-weight:600;'>Copy</a></td>"
            "</tr>"
            "<tr>"
            "<td colspan='2' style='padding:8px 10px; font-family:Cascadia Code,Consolas,monospace; "
            "font-size:12px; color:#E2E8F0; line-height:1.45; "
            "white-space:pre-wrap; word-wrap:break-word;'>"
            f"{escaped_code}</td>"
            "</tr>"
            "</table>"
        )
        pos = m.end()

    tail = md_text[pos:]
    if tail.strip():
        parts.append(_render_prose_block(tail))
    return "".join(parts)


def render_markdown_html(
    md_text: str,
    thinking_notes: list[str] | None = None,
    tool_steps: list[dict] | None = None,
) -> tuple[str, list[str]]:
    """Single-block helper (backward compatible)."""
    code_blocks: list[str] = []
    body = _render_md_segment(md_text, code_blocks, thinking_notes, tool_steps)
    full_html = (
        "<html><body style='color:#E2E8F0; font-family:Segoe UI Variable,Segoe UI,sans-serif; "
        "font-size:13px; margin:0; padding:0; word-wrap:break-word;'>"
        + body
        + "</body></html>"
    )
    return full_html, code_blocks


def render_thread_html(turns: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """Render a full multi-turn conversation thread with wrapped prose, tools, and snippet Copy links."""
    code_blocks: list[str] = []
    blocks: list[str] = []

    for turn in turns:
        role = turn.get("role", "assistant")
        text = turn.get("content", "")
        if role == "user":
            atts = turn.get("attachments") or []
            att_html = ""
            if atts:
                names = ", ".join(Path(a).name for a in atts)
                att_html = f"<div style='color:#93C5FD; font-size:11px; margin-bottom:2px;'>Attached: {html.escape(names)}</div>"
            escaped_user = html.escape(text).replace("\n", "<br>")
            blocks.append(
                "<div style='background-color:#1A1E2B; border:1px solid #2A3042; "
                "border-radius:10px; padding:7px 10px; margin:6px 0 8px 0;'>"
                "<div style='color:#A5B4FC; font-size:11px; font-weight:600; margin-bottom:2px;'>You</div>"
                f"{att_html}"
                f"<div style='color:#F8FAFC; font-size:13px; line-height:1.4;'>{escaped_user}</div>"
                "</div>"
            )
        else:
            agent_label = html.escape(turn.get("agent_label") or "TARA")
            seg = _render_md_segment(
                text,
                code_blocks,
                thinking_notes=turn.get("thinking_notes"),
                tool_steps=turn.get("tool_steps"),
            )
            blocks.append(
                "<div style='margin:4px 0 10px 0; padding:2px 2px;'>"
                f"<div style='color:#94A3B8; font-size:11px; font-weight:600; margin-bottom:4px;'>✦ {agent_label}</div>"
                f"{seg}"
                "</div>"
            )

    full_html = (
        "<html><body style='color:#E2E8F0; font-family:Segoe UI Variable,Segoe UI,sans-serif; "
        "font-size:13px; margin:0; padding:0; word-wrap:break-word;'>"
        + "".join(blocks)
        + "</body></html>"
    )
    return full_html, code_blocks
