"""Modern Antigravity-inspired native Qt chat bubbles, code cards, tool chips, and composer."""

from __future__ import annotations

import datetime as _dt
import html
import re
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QDesktopServices,
    QImage,
    QKeyEvent,
    QKeySequence,
    QPixmap,
    QTextOption,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from config import CAPTURES_DIR

_FENCE_RE = re.compile(r"```([a-zA-Z0-9_+-]*)\n(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_ITALIC_RE = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


def save_clipboard_image(qimg: QImage) -> Path:
    CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
    ts = _dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:18]
    out_path = CAPTURES_DIR / f"paste_{ts}.png"
    qimg.save(str(out_path), "PNG")
    return out_path


def _format_inline_html(text: str) -> str:
    placeholders: list[str] = []

    def _stash(m: re.Match) -> str:
        idx = len(placeholders)
        code = (
            "<code style='background-color:#242428; color:#E4E4E7; "
            "font-family:Cascadia Code,Consolas,monospace; font-size:12px; "
            "padding:1px 5px; border-radius:4px;'>"
            f"{html.escape(m.group(1))}</code>"
        )
        placeholders.append(code)
        return f"\x00C{idx}\x00"

    escaped = _INLINE_CODE_RE.sub(_stash, text)
    escaped = html.escape(escaped)
    escaped = _LINK_RE.sub(
        lambda m: f"<a href='{m.group(2)}' style='color:#D4D4D8; text-decoration:underline;'>{m.group(1)}</a>",
        escaped,
    )
    escaped = _BOLD_RE.sub(r"<b style='color:#FFFFFF; font-weight:600;'>\1</b>", escaped)
    escaped = _ITALIC_RE.sub(r"<i style='color:#D4D4D8;'>\1</i>", escaped)
    for idx, c in enumerate(placeholders):
        escaped = escaped.replace(f"\x00C{idx}\x00", c)
    return escaped


def prose_markdown_to_html(md_text: str) -> str:
    """Convert non-fenced markdown prose into warm, Antigravity-style dark HTML."""
    lines = md_text.splitlines()
    out: list[str] = []
    in_ul = False
    in_ol = False

    def _close() -> None:
        nonlocal in_ul, in_ol
        if in_ul:
            out.append("</ul>")
            in_ul = False
        if in_ol:
            out.append("</ol>")
            in_ol = False

    for raw in lines:
        s = raw.rstrip().strip()
        if not s:
            _close()
            continue

        hm = re.match(r"^(#{1,4})\s+(.+)$", s)
        if hm:
            _close()
            lvl = len(hm.group(1))
            sz = {1: 17, 2: 15.5, 3: 14, 4: 13.5}[lvl]
            out.append(
                f"<div style='color:#FFFFFF; font-size:{sz}px; font-weight:600; "
                f"margin:12px 0 5px 0;'>{_format_inline_html(hm.group(2))}</div>"
            )
            continue

        um = re.match(r"^[-*•]\s+(.+)$", s)
        if um:
            if in_ol:
                out.append("</ol>")
                in_ol = False
            if not in_ul:
                out.append("<ul style='margin:6px 0 8px 18px; padding:0;'>")
                in_ul = True
            out.append(
                f"<li style='margin:4px 0; line-height:1.58; color:#E4E4E7;'>"
                f"{_format_inline_html(um.group(1))}</li>"
            )
            continue

        om = re.match(r"^\d+\.\s+(.+)$", s)
        if om:
            if in_ul:
                out.append("</ul>")
                in_ul = False
            if not in_ol:
                out.append("<ol style='margin:6px 0 8px 20px; padding:0;'>")
                in_ol = True
            out.append(
                f"<li style='margin:4px 0; line-height:1.58; color:#E4E4E7;'>"
                f"{_format_inline_html(om.group(1))}</li>"
            )
            continue

        if s.startswith(">"):
            _close()
            out.append(
                "<div style='border-left:2px solid #44444A; padding-left:10px; "
                f"margin:6px 0; color:#A1A1AA; line-height:1.5;'>"
                f"{_format_inline_html(s.lstrip('>').strip())}</div>"
            )
            continue

        if re.match(r"^[-*_]{3,}$", s):
            _close()
            out.append("<hr style='border:none; border-top:1px solid #2A2A2E; margin:10px 0;'>")
            continue

        _close()
        out.append(
            f"<div style='margin:6px 0; line-height:1.62; color:#E4E4E7;'>"
            f"{_format_inline_html(s)}</div>"
        )

    _close()
    return "".join(out)


def split_markdown_blocks(md_text: str) -> list[tuple[str, str, str]]:
    """Split markdown into [('prose', '', text), ('code', lang, code), ...]."""
    blocks: list[tuple[str, str, str]] = []
    pos = 0
    for m in _FENCE_RE.finditer(md_text):
        before = md_text[pos : m.start()]
        if before.strip():
            blocks.append(("prose", "", before))
        lang = (m.group(1) or "code").strip()
        code = m.group(2)
        if code.endswith("\n"):
            code = code[:-1]
        blocks.append(("code", lang, code))
        pos = m.end()
    tail = md_text[pos:]
    if tail.strip():
        blocks.append(("prose", "", tail))
    return blocks


# ── Native Code Block Card with Real Copy Button ──────────────────────────────

class CodeBlockCard(QFrame):
    """Dark code card with language badge, wrapped monospace code, and native Copy button."""

    def __init__(self, lang: str, code: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._code = code
        self.setObjectName("CodeCard")
        self.setStyleSheet(
            "QFrame#CodeCard { background-color: #19191C; border: 1px solid #2A2A2F; border-radius: 10px; }"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header bar
        hdr = QFrame()
        hdr.setStyleSheet(
            "QFrame { background-color: #202024; border-bottom: 1px solid #2A2A2F; "
            "border-top-left-radius: 10px; border-top-right-radius: 10px; }"
        )
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(12, 5, 8, 5)

        lang_lbl = QLabel(lang or "code")
        lang_lbl.setStyleSheet("color: #8E8E93; font-size: 11px; font-weight: 500; background: transparent;")
        hl.addWidget(lang_lbl)
        hl.addStretch(1)

        self.copy_btn = QPushButton("Copy")
        self.copy_btn.setCursor(Qt.PointingHandCursor)
        self.copy_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #A1A1AA; border: none; "
            "font-size: 11px; font-weight: 500; padding: 2px 8px; border-radius: 5px; }"
            "QPushButton:hover { background-color: rgba(255,255,255,14); color: #FFFFFF; }"
        )
        self.copy_btn.clicked.connect(self._copy)
        hl.addWidget(self.copy_btn)
        root.addWidget(hdr)

        # Code body (word-wrapped cleanly, selectable!)
        code_lbl = QLabel()
        code_lbl.setTextFormat(Qt.PlainText)
        code_lbl.setText(code)
        code_lbl.setWordWrap(True)
        code_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        code_lbl.setStyleSheet(
            "QLabel { color: #E4E4E7; font-family: 'Cascadia Code', 'Consolas', monospace; "
            "font-size: 12px; padding: 10px 12px; background: transparent; }"
        )
        root.addWidget(code_lbl)

    def _copy(self) -> None:
        QApplication.clipboard().setText(self._code)
        self.copy_btn.setText("✓ Copied")
        self.copy_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #4ADE80; border: none; "
            "font-size: 11px; font-weight: 600; padding: 2px 8px; }"
        )
        QTimer.singleShot(1500, self._reset_btn)

    def _reset_btn(self) -> None:
        self.copy_btn.setText("Copy")
        self.copy_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #A1A1AA; border: none; "
            "font-size: 11px; font-weight: 500; padding: 2px 8px; border-radius: 5px; }"
            "QPushButton:hover { background-color: rgba(255,255,255,14); color: #FFFFFF; }"
        )


# ── Right-Aligned User Message Bubble (Antigravity Style) ─────────────────────

class UserBubble(QWidget):
    """Right-aligned warm charcoal bubble for user prompts + optional image thumbnails."""

    def __init__(
        self,
        text: str,
        attachments: list[str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(48, 6, 4, 6)
        row.addStretch(1)

        card = QFrame()
        card.setObjectName("UserBubbleCard")
        card.setStyleSheet(
            "QFrame#UserBubbleCard { background-color: #262629; "
            "border: 1px solid #323236; border-radius: 16px; }"
        )
        card.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        card.setMaximumWidth(520)

        vl = QVBoxLayout(card)
        vl.setContentsMargins(14, 10, 14, 10)
        vl.setSpacing(6)

        if attachments:
            att_row = QHBoxLayout()
            att_row.setSpacing(6)
            for fp in attachments:
                p = Path(fp)
                if p.exists() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
                    thumb = QLabel()
                    pix = QPixmap(str(p)).scaled(
                        QSize(64, 44), Qt.KeepAspectRatio, Qt.SmoothTransformation
                    )
                    thumb.setPixmap(pix)
                    thumb.setStyleSheet("border: 1px solid #3F3F46; border-radius: 6px;")
                    att_row.addWidget(thumb)
                else:
                    chip = QLabel(p.name)
                    chip.setStyleSheet(
                        "background-color: #1C1C1F; color: #A1A1AA; font-size: 11px; "
                        "padding: 2px 7px; border-radius: 6px;"
                    )
                    att_row.addWidget(chip)
            att_row.addStretch(1)
            vl.addLayout(att_row)

        if text.strip():
            lbl = QLabel(text.strip())
            lbl.setWordWrap(True)
            lbl.setTextFormat(Qt.PlainText)
            lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lbl.setStyleSheet(
                "QLabel { color: #F4F4F5; font-size: 13.5px; line-height: 1.5; background: transparent; }"
            )
            vl.addWidget(lbl)

        row.addWidget(card)


# ── Collapsible Thinking & Tool Activity Strip ────────────────────────────────

class ActivityStrip(QFrame):
    """Subtle Antigravity-style collapsible activity pill showing thinking & tool calls."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._expanded = True
        self._thinking: list[str] = []
        self._tools: list[dict] = []

        self.setStyleSheet("QFrame { background: transparent; border: none; }")
        vl = QVBoxLayout(self)
        vl.setContentsMargins(0, 0, 0, 4)
        vl.setSpacing(4)

        self.toggle_btn = QPushButton()
        self.toggle_btn.setCursor(Qt.PointingHandCursor)
        self.toggle_btn.setStyleSheet(
            "QPushButton { text-align: left; background: transparent; border: none; "
            "color: #8E8E93; font-size: 12px; font-weight: 500; padding: 2px 0; }"
            "QPushButton:hover { color: #D4D4D8; }"
        )
        self.toggle_btn.clicked.connect(self._toggle)
        vl.addWidget(self.toggle_btn, 0, Qt.AlignLeft)

        self.details_box = QFrame()
        self.details_box.setStyleSheet(
            "QFrame { background-color: #1A1A1D; border: 1px solid #27272A; border-radius: 10px; }"
        )
        self.details_layout = QVBoxLayout(self.details_box)
        self.details_layout.setContentsMargins(10, 6, 10, 6)
        self.details_layout.setSpacing(3)
        vl.addWidget(self.details_box)

        self.hide()

    def _toggle(self) -> None:
        self._expanded = not self._expanded
        self.details_box.setVisible(self._expanded)
        self._refresh_header()

    def collapse(self) -> None:
        self._expanded = False
        self.details_box.hide()
        self._refresh_header()

    def update_activity(self, thinking: list[str], tools: list[dict]) -> None:
        self._thinking = list(thinking)
        self._tools = list(tools)
        if not self._thinking and not self._tools:
            self.hide()
            return

        self.show()
        self._refresh_header()

        while self.details_layout.count():
            item = self.details_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        for note in self._thinking:
            lbl = QLabel(f"✦  {note}")
            lbl.setWordWrap(True)
            lbl.setStyleSheet("color: #8E8E93; font-size: 11.5px; background: transparent;")
            self.details_layout.addWidget(lbl)

        for step in self._tools:
            done = step.get("state") == "DONE"
            icon = "✓" if done else "⟳"
            color = "#4ADE80" if done else "#F3B082"
            name = str(step.get("tool_name", "tool"))
            summary = str(step.get("summary", ""))
            dur = float(step.get("duration", 0.0) or 0.0)
            dur_str = f" ({dur:.1f}s)" if done and dur > 0 else ""
            arg_str = f" · {summary}" if summary else ""
            lbl = QLabel(
                f"<span style='color:{color};'>{icon}</span> "
                f"<span style='color:#E4E4E7; font-family:Cascadia Code,Consolas,monospace;'>"
                f"{html.escape(name)}</span>"
                f"<span style='color:#8E8E93;'>{html.escape(arg_str + dur_str)}</span>"
            )
            lbl.setWordWrap(True)
            lbl.setStyleSheet("font-size: 11.5px; background: transparent;")
            self.details_layout.addWidget(lbl)

        self.details_box.setVisible(self._expanded)

    def _refresh_header(self) -> None:
        arrow = "▾" if self._expanded else "▸"
        parts: list[str] = []
        if self._thinking:
            parts.append(self._thinking[-1].split("(")[0].strip())
        if self._tools:
            active = [t for t in self._tools if t.get("state") != "DONE"]
            if active:
                parts.append(f"Running {active[-1].get('tool_name', 'tool')}…")
            else:
                n = len(self._tools)
                parts.append(f"Used {n} tool{'s' if n != 1 else ''}")
        summary = " · ".join(parts) or "Activity"
        self.toggle_btn.setText(f"{summary}  {arrow}")


# ── Clean Borderless Assistant Message (Antigravity Style) ────────────────────

class AssistantMessage(QWidget):
    """Left-aligned, borderless assistant turn with throttled in-place streaming (zero flicker)."""

    def __init__(
        self,
        initial_md: str = "",
        thinking: list[str] | None = None,
        tools: list[dict] | None = None,
        timestamp_label: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._raw_md = initial_md
        self._pending_md: str | None = None
        self._stream_label: QLabel | None = None
        self._ts_label = timestamp_label or _dt.datetime.now().strftime("%H:%M")

        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(75)  # ~13 FPS smooth throttled streaming
        self._flush_timer.timeout.connect(self._flush_stream_label)

        vl = QVBoxLayout(self)
        vl.setContentsMargins(6, 4, 16, 12)
        vl.setSpacing(6)

        self.activity = ActivityStrip(self)
        vl.addWidget(self.activity)

        self.body_container = QWidget()
        self.body_layout = QVBoxLayout(self.body_container)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(8)
        vl.addWidget(self.body_container)

        # Subtle Antigravity-style footer (Copy button + timestamp)
        self.footer = QWidget()
        fl = QHBoxLayout(self.footer)
        fl.setContentsMargins(0, 2, 0, 0)
        fl.setSpacing(10)

        self.copy_btn = QPushButton("Copy")
        self.copy_btn.setCursor(Qt.PointingHandCursor)
        self.copy_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; color: #71717A; "
            "font-size: 11px; padding: 2px 4px; border-radius: 4px; }"
            "QPushButton:hover { color: #E4E4E7; background-color: rgba(255,255,255,10); }"
        )
        self.copy_btn.clicked.connect(self._copy_all)
        fl.addWidget(self.copy_btn)

        self.ts_lbl = QLabel(self._ts_label)
        self.ts_lbl.setStyleSheet("color: #52525B; font-size: 11px; background: transparent;")
        fl.addWidget(self.ts_lbl)
        fl.addStretch(1)
        self.footer.hide()
        vl.addWidget(self.footer)

        if thinking or tools:
            self.activity.update_activity(thinking or [], tools or [])
        if initial_md:
            self.set_markdown(initial_md, finished=True)

    def update_activity(self, thinking: list[str], tools: list[dict]) -> None:
        self.activity.update_activity(thinking, tools)

    def _clear_body(self) -> None:
        self._stream_label = None
        while self.body_layout.count():
            item = self.body_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _flush_stream_label(self) -> None:
        if self._pending_md is None:
            return
        text = self._pending_md
        self._pending_md = None
        if self._stream_label is None:
            self._clear_body()
            lbl = QLabel()
            lbl.setTextFormat(Qt.PlainText)
            lbl.setWordWrap(True)
            lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lbl.setStyleSheet(
                "QLabel { color: #E4E4E7; font-size: 13.5px; line-height: 1.6; background: transparent; }"
            )
            self._stream_label = lbl
            self.body_layout.addWidget(lbl)
        self._stream_label.setText(text)

    def set_markdown(self, md_text: str, *, finished: bool = False) -> None:
        self._raw_md = md_text
        if not finished:
            if not md_text.strip():
                self._clear_body()
                lbl = QLabel("Thinking…")
                lbl.setStyleSheet("color: #71717A; font-style: italic; font-size: 13px;")
                self.body_layout.addWidget(lbl)
                return
            # Fast throttled in-place text update during streaming (zero widget teardown!)
            self._pending_md = md_text
            if not self._flush_timer.isActive():
                self._flush_timer.start()
            return

        # Final render: stop timer and build crisp rich prose + native CodeBlockCards once
        self._flush_timer.stop()
        self._pending_md = None
        self._clear_body()

        if not md_text.strip():
            lbl = QLabel("*(Empty response)*")
            lbl.setStyleSheet("color: #71717A; font-style: italic; font-size: 13px;")
            self.body_layout.addWidget(lbl)
            return

        for kind, lang, content in split_markdown_blocks(md_text):
            if kind == "code":
                self.body_layout.addWidget(CodeBlockCard(lang, content))
            else:
                lbl = QLabel()
                lbl.setTextFormat(Qt.RichText)
                lbl.setText(prose_markdown_to_html(content))
                lbl.setWordWrap(True)
                lbl.setOpenExternalLinks(False)
                lbl.linkActivated.connect(lambda url: QDesktopServices.openUrl(url))
                lbl.setTextInteractionFlags(
                    Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse
                )
                lbl.setStyleSheet(
                    "QLabel { color: #E4E4E7; font-size: 13.5px; background: transparent; }"
                )
                self.body_layout.addWidget(lbl)

        self.footer.show()
        if self.activity.isVisible():
            self.activity.collapse()

    def _copy_all(self) -> None:
        if self._raw_md:
            QApplication.clipboard().setText(self._raw_md)
            self.copy_btn.setText("✓ Copied")
            QTimer.singleShot(1400, lambda: self.copy_btn.setText("Copy"))


# ── Multiline Auto-Growing Composer Input (Ctrl+V Paste Images!) ──────────────

class ComposerEdit(QPlainTextEdit):
    """Auto-growing multiline input: Enter sends, Shift+Enter newline, Ctrl+V pastes images/files."""

    submit_requested = Signal()
    files_pasted = Signal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setPlaceholderText("Ask anything, Ctrl+V to paste images…")
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMinimumHeight(34)
        self.setMaximumHeight(120)
        self.setFixedHeight(36)
        self.textChanged.connect(self._adjust_height)

    def _adjust_height(self) -> None:
        doc_lines = max(1, int(self.document().blockCount()))
        h = min(116, max(36, doc_lines * 21 + 14))
        self.setFixedHeight(h)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        if event.matches(QKeySequence.Paste):
            if self._try_paste_media():
                event.accept()
                return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not (
            event.modifiers() & Qt.ShiftModifier
        ):
            event.accept()
            self.submit_requested.emit()
            return
        super().keyPressEvent(event)

    def _try_paste_media(self) -> bool:
        cb = QApplication.clipboard()
        mime = cb.mimeData()
        if mime is None:
            return False
        if mime.hasUrls():
            local_files = [
                u.toLocalFile()
                for u in mime.urls()
                if u.isLocalFile() and Path(u.toLocalFile()).is_file()
            ]
            if local_files:
                self.files_pasted.emit(local_files)
                return True
        if mime.hasImage():
            qimg = cb.image()
            if not qimg.isNull():
                saved = save_clipboard_image(qimg)
                self.files_pasted.emit([str(saved)])
                return True
        return False
