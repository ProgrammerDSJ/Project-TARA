"""Project TARA — Warm Charcoal Antigravity-Inspired Floating Chat Window & Orb."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QGuiApplication,
    QIcon,
    QImage,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from adapters.agy_adapter import FALLBACK_MODELS
from capture import (
    exclude_window_from_capture,
    list_audio_devices,
    list_capturable_windows,
)
from chat_widgets import (
    AssistantMessage,
    ComposerEdit,
    UserBubble,
    save_clipboard_image,
)
from config import CAPTURES_DIR, TaraConfig
from startup import is_startup_enabled, set_startup_enabled
from voice.audio_cleaner import AudioCleaner
from voice.enroll_dialog import VoiceEnrollDialog
from voice.stt_engine import WHISPER_MODELS
from voice.voiceprint import VoiceprintManager


# ── Clean Vector Icon Helpers ─────────────────────────────────────────────────

def _draw_spark(p: QPainter, cx: float, cy: float, r: float, color: QColor) -> None:
    path = QPainterPath()
    inner = r * 0.28
    path.moveTo(cx, cy - r)
    path.quadTo(cx + inner * 0.3, cy - inner * 0.3, cx + r, cy)
    path.quadTo(cx + inner * 0.3, cy + inner * 0.3, cx, cy + r)
    path.quadTo(cx - inner * 0.3, cy + inner * 0.3, cx - r, cy)
    path.quadTo(cx - inner * 0.3, cy - inner * 0.3, cx, cy - r)
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawPath(path)


def make_icon(kind: str, color: str = "#A1A1AA", size: int = 18) -> QIcon:
    pix = QPixmap(size * 2, size * 2)
    pix.setDevicePixelRatio(2.0)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    c = QColor(color)
    pen = QPen(c, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    s = float(size)
    m = 3.2

    if kind == "spark":
        _draw_spark(p, s / 2, s / 2, s * 0.40, c)
    elif kind == "plus":
        p.drawLine(int(s / 2), int(4.5), int(s / 2), int(s - 4.5))
        p.drawLine(int(4.5), int(s / 2), int(s - 4.5), int(s / 2))
    elif kind == "snip":
        L = 3.6
        p.drawLine(int(m), int(m + L), int(m), int(m))
        p.drawLine(int(m), int(m), int(m + L), int(m))
        p.drawLine(int(s - m - L), int(m), int(s - m), int(m))
        p.drawLine(int(s - m), int(m), int(s - m), int(m + L))
        p.drawLine(int(m), int(s - m - L), int(m), int(s - m))
        p.drawLine(int(m), int(s - m), int(m + L), int(s - m))
        p.drawLine(int(s - m - L), int(s - m), int(s - m), int(s - m))
        p.drawLine(int(s - m), int(s - m), int(s - m), int(s - m - L))
    elif kind == "record":
        p.drawEllipse(QRectF(m, m, s - 2 * m, s - 2 * m))
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        r = 3.0
        p.drawEllipse(QRectF(s / 2 - r, s / 2 - r, r * 2, r * 2))
    elif kind == "mic":
        # Minimalist Antigravity-style microphone capsule + stand
        p.drawRoundedRect(QRectF(s / 2 - 2.6, 3.0, 5.2, 8.0), 2.6, 2.6)
        p.drawArc(QRectF(s / 2 - 5.0, 6.2, 10.0, 7.2), 180 * 16, 180 * 16)
        p.drawLine(int(s / 2), int(13.4), int(s / 2), int(15.6))
        p.drawLine(int(s / 2 - 2.6), int(15.6), int(s / 2 + 2.6), int(15.6))
    elif kind == "stop":
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(5, 5, s - 10, s - 10), 2.0, 2.0)
    elif kind == "arrow_right":
        p.drawLine(int(4.5), int(s / 2), int(s - 4.5), int(s / 2))
        p.drawLine(int(s - 4.5), int(s / 2), int(s - 8.5), int(s / 2 - 4))
        p.drawLine(int(s - 4.5), int(s / 2), int(s - 8.5), int(s / 2 + 4))
    elif kind == "history":
        p.drawEllipse(QRectF(3.5, 3.5, s - 7.0, s - 7.0))
        p.drawLine(int(s / 2), int(6.0), int(s / 2), int(s / 2))
        p.drawLine(int(s / 2), int(s / 2), int(s / 2 + 3.2), int(s / 2 + 2.0))
    elif kind == "more":
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        for dx in (-4.2, 0.0, 4.2):
            p.drawEllipse(QRectF(s / 2 + dx - 1.2, s / 2 - 1.2, 2.4, 2.4))
    elif kind == "close":
        p.drawLine(5, 5, int(s - 5), int(s - 5))
        p.drawLine(int(s - 5), 5, 5, int(s - 5))
    elif kind == "expand":
        p.drawLine(int(s - 4), 4, int(s - 9), 4)
        p.drawLine(int(s - 4), 4, int(s - 4), 9)
        p.drawLine(int(s - 4), 4, int(s / 2 + 1), int(s / 2 - 1))
        p.drawLine(4, int(s - 4), 9, int(s - 4))
        p.drawLine(4, int(s - 4), 4, int(s - 9))
        p.drawLine(4, int(s - 4), int(s / 2 - 1), int(s / 2 + 1))
    elif kind == "collapse":
        p.drawLine(int(s / 2 + 1), int(s / 2 - 1), int(s - 4), 4)
        p.drawLine(int(s / 2 + 1), int(s / 2 - 1), int(s / 2 + 6), int(s / 2 - 1))
        p.drawLine(int(s / 2 + 1), int(s / 2 - 1), int(s / 2 + 1), int(s / 2 - 6))
        p.drawLine(int(s / 2 - 1), int(s / 2 + 1), 4, int(s - 4))
        p.drawLine(int(s / 2 - 1), int(s / 2 + 1), int(s / 2 - 6), int(s / 2 + 1))
        p.drawLine(int(s / 2 - 1), int(s / 2 + 1), int(s / 2 - 1), int(s / 2 + 6))

    p.end()
    return QIcon(pix)


# ── Antigravity Warm Charcoal Theme ───────────────────────────────────────────

THEME_STYLE = """
QWidget {
    font-family: "Segoe UI Variable", "Segoe UI", -apple-system, sans-serif;
}
QFrame#Shell {
    background-color: #141414;
    border: 1px solid #2A2A2E;
    border-radius: 18px;
}
QFrame#HeaderBar {
    background-color: #141414;
    border-bottom: 1px solid #232327;
    border-top-left-radius: 18px;
    border-top-right-radius: 18px;
}
QFrame#ComposerCard {
    background-color: #1C1C1F;
    border: 1px solid #2E2E33;
    border-radius: 16px;
}
QPlainTextEdit#ComposerInput {
    background: transparent;
    border: none;
    color: #F4F4F5;
    font-size: 13.5px;
    selection-background-color: rgba(243, 176, 130, 90);
    padding: 2px 2px;
}
QPushButton#IconBtn {
    background: transparent;
    border: none;
    border-radius: 8px;
    padding: 0px;
}
QPushButton#IconBtn:hover {
    background-color: rgba(255, 255, 255, 14);
}
QPushButton#IconBtn:pressed {
    background-color: rgba(255, 255, 255, 24);
}
QPushButton#GhostPicker {
    background: transparent;
    color: #A1A1AA;
    border: none;
    border-radius: 8px;
    padding: 4px 8px;
    font-size: 12px;
    font-weight: 500;
}
QPushButton#GhostPicker:hover {
    background-color: rgba(255, 255, 255, 12);
    color: #F4F4F5;
}
QPushButton#SendBtn {
    background-color: #F3B082;
    border: none;
    border-radius: 14px;
}
QPushButton#SendBtn:hover {
    background-color: #F7C49E;
}
QPushButton#SendBtn:disabled {
    background-color: #2E2E33;
}
QPushButton#ChipBtn {
    background-color: #232327;
    color: #D4D4D8;
    border: 1px solid #323238;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 500;
}
QPushButton#ChipBtn:hover {
    background-color: #2E2E34;
    color: #FFFFFF;
}
QScrollArea#ChatScroll {
    background: transparent;
    border: none;
}
QScrollArea#ChatScroll > QWidget > QWidget {
    background: transparent;
}
QScrollBar:vertical {
    background: transparent;
    width: 6px;
    margin: 4px 0;
}
QScrollBar::handle:vertical {
    background: rgba(161, 161, 170, 55);
    border-radius: 3px;
    min-height: 28px;
}
QScrollBar::handle:vertical:hover {
    background: rgba(161, 161, 170, 110);
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QMenu {
    background-color: #1C1C1F;
    color: #E4E4E7;
    border: 1px solid #2E2E34;
    border-radius: 10px;
    padding: 4px;
    font-size: 12px;
}
QMenu::item {
    padding: 6px 14px;
    border-radius: 6px;
}
QMenu::item:selected {
    background-color: #2A2A30;
    color: #FFFFFF;
}
QMenu::separator {
    height: 1px;
    background: #2A2A30;
    margin: 4px 8px;
}
"""


class FloatingOrb(QWidget):
    """Subtle 38x38 floating spark button tucked at bottom-right until clicked."""

    clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Project TARA Orb")
        self.setWindowFlags(Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedSize(38, 38)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Project TARA (Ctrl+Shift+Space)")

        self._hovered = False
        self._busy = False
        self._drag_origin: QPoint | None = None
        self._dragged = False

        screen = QGuiApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            self.move(avail.right() - 56, avail.bottom() - 56)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        exclude_window_from_capture(self)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.update()

    def enterEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = True
        self.update()

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = False
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        bg_alpha = 242 if self._hovered else 185
        border_col = QColor(243, 176, 130, 140) if self._busy else QColor(255, 255, 255, 55 if self._hovered else 28)
        p.setBrush(QColor(20, 20, 22, bg_alpha))
        p.setPen(QPen(border_col, 1.0))
        p.drawEllipse(QRectF(2, 2, 34, 34))

        spark_color = (
            QColor("#F3B082")
            if self._busy
            else (QColor("#FFFFFF") if self._hovered else QColor(228, 228, 231, 220))
        )
        _draw_spark(p, 19.0, 19.0, 7.5, spark_color)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.LeftButton:
            self._drag_origin = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._dragged = False
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_origin is not None and (event.buttons() & Qt.LeftButton):
            new_pos = event.globalPosition().toPoint() - self._drag_origin
            if (new_pos - self.pos()).manhattanLength() > 4:
                self._dragged = True
            self.move(new_pos)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.LeftButton:
            was_drag = self._dragged
            self._drag_origin = None
            self._dragged = False
            if not was_drag:
                self.clicked.emit()


class RecordingBadge(QWidget):
    """Minimal floating recording timer pill at top-center while recording is active."""

    stop_clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Project TARA Recording")
        self.setWindowFlags(Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._seconds = 0
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        frame = QFrame()
        frame.setStyleSheet(
            "QFrame { background-color: #18181B; "
            "border: 1px solid rgba(248, 113, 113, 130); border-radius: 15px; }"
        )
        layout.addWidget(frame)

        row = QHBoxLayout(frame)
        row.setContentsMargins(12, 4, 6, 4)
        row.setSpacing(8)

        dot = QLabel("●")
        dot.setStyleSheet("color: #EF4444; font-size: 10px;")
        self.time_lbl = QLabel("00:00")
        self.time_lbl.setStyleSheet("color: #F4F4F5; font-size: 12px; font-weight: 600;")
        stop_btn = QPushButton()
        stop_btn.setIcon(make_icon("stop", "#F87171", 14))
        stop_btn.setFixedSize(22, 22)
        stop_btn.setCursor(Qt.PointingHandCursor)
        stop_btn.setToolTip("Stop recording (Ctrl+Shift+R)")
        stop_btn.setStyleSheet(
            "QPushButton { background: rgba(239, 68, 68, 35); border: none; border-radius: 11px; }"
            "QPushButton:hover { background: rgba(239, 68, 68, 80); }"
        )
        stop_btn.clicked.connect(self.stop_clicked.emit)

        row.addWidget(dot)
        row.addWidget(self.time_lbl)
        row.addWidget(stop_btn)
        self.adjustSize()

    def start_badge(self) -> None:
        self._seconds = 0
        self.time_lbl.setText("00:00")
        self.adjustSize()
        screen = QGuiApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            self.move(avail.center().x() - self.width() // 2, avail.top() + 14)
        self._timer.start()
        self.show()
        exclude_window_from_capture(self)
        self.raise_()

    def stop_badge(self) -> None:
        self._timer.stop()
        self.hide()

    def _tick(self) -> None:
        self._seconds += 1
        m, s = divmod(self._seconds, 60)
        self.time_lbl.setText(f"{m:02d}:{s:02d}")


class SpotlightWidget(QWidget):
    """Warm-charcoal Antigravity-inspired floating chat window that starts compact and expands cleanly."""

    send_requested = Signal(str, list)
    snip_requested = Signal()
    fullscreen_requested = Signal()
    window_capture_requested = Signal(int)
    record_requested = Signal()
    dictate_requested = Signal()
    new_session_requested = Signal()
    resume_chat_requested = Signal(str)
    settings_requested = Signal()
    voice_enroll_requested = Signal()
    toggle_wake_requested = Signal()
    toggle_orb_requested = Signal()
    adapter_selected = Signal(str)
    model_selected = Signal(str)
    quit_requested = Signal()

    COMPACT_WIDTH = 640
    EXPANDED_WIDTH = 880
    CHAT_HEIGHT = 560
    EXPANDED_HEIGHT = 720

    def __init__(
        self,
        current_adapter: str = "agy",
        adapters: list[tuple[str, str]] | None = None,
        current_model: str = "",
    ) -> None:
        super().__init__()
        self.setWindowTitle("Project TARA")
        self.setWindowFlags(Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAcceptDrops(True)
        self.setStyleSheet(THEME_STYLE)
        self.setMouseTracking(True)

        self._attachments: list[str] = []
        self._busy = False
        self._recording = False
        self._dictating = False
        self._dictate_filtered = False
        self._dictate_seconds = 0
        self._wake_enabled = True
        self._wake_phrase = "Hey TARA"
        self._dictate_timer = QTimer(self)
        self._dictate_timer.setInterval(1000)
        self._dictate_timer.timeout.connect(self._tick_dictate)
        self._expanded = False
        self._user_resized = False
        self._has_messages = False
        self._stream_text = ""
        self._thinking_notes: list[str] = []
        self._tool_steps: list[dict] = []
        self._live_assistant: AssistantMessage | None = None
        self._adapters: list[tuple[str, str]] = adapters or [("agy", "Antigravity")]
        self._current_adapter: str = current_adapter
        self._models: list[tuple[str, str]] = list(FALLBACK_MODELS)
        self._current_model: str = current_model
        self._recent_chats: list[dict] = []

        self._drag_offset: QPoint | None = None
        self._resize_edge: str | None = None
        self._resize_start_pos: QPoint | None = None
        self._resize_start_geo = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)

        self.shell = QFrame()
        self.shell.setObjectName("Shell")
        self.shell.setMouseTracking(True)
        self.shell.installEventFilter(self)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(32)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 175))
        self.shell.setGraphicsEffect(shadow)
        outer.addWidget(self.shell)

        root = QVBoxLayout(self.shell)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── 1. Slim Antigravity-style Top Header Bar ──────────────────────────
        self.header_bar = QFrame()
        self.header_bar.setObjectName("HeaderBar")
        self.header_bar.setFixedHeight(42)
        self.header_bar.setMouseTracking(True)
        self.header_bar.installEventFilter(self)
        hl = QHBoxLayout(self.header_bar)
        hl.setContentsMargins(16, 0, 10, 0)
        hl.setSpacing(6)

        self.spark_lbl = QLabel()
        self.spark_lbl.setPixmap(make_icon("spark", "#F3B082", 16).pixmap(16, 16))
        self.spark_lbl.setFixedSize(18, 18)
        hl.addWidget(self.spark_lbl)

        self.crumb_prefix = QLabel("TARA  /")
        self.crumb_prefix.setStyleSheet("color: #71717A; font-size: 12.5px; font-weight: 500; background: transparent;")
        hl.addWidget(self.crumb_prefix)

        self.title_lbl = QLabel("New Conversation")
        self.title_lbl.setStyleSheet("color: #E4E4E7; font-size: 12.5px; font-weight: 500; background: transparent;")
        hl.addWidget(self.title_lbl)

        hl.addStretch(1)

        self.status_badge = QLabel("")
        self.status_badge.setStyleSheet("color: #F3B082; font-size: 11px; background: transparent; padding-right: 4px;")
        hl.addWidget(self.status_badge)

        self.new_btn = QPushButton()
        self.new_btn.setObjectName("IconBtn")
        self.new_btn.setIcon(make_icon("plus", "#A1A1AA", 15))
        self.new_btn.setFixedSize(28, 28)
        self.new_btn.setCursor(Qt.PointingHandCursor)
        self.new_btn.setToolTip("New conversation")
        self.new_btn.clicked.connect(self._clear_session)
        hl.addWidget(self.new_btn)

        self.history_btn = QPushButton()
        self.history_btn.setObjectName("IconBtn")
        self.history_btn.setIcon(make_icon("history", "#A1A1AA", 15))
        self.history_btn.setFixedSize(28, 28)
        self.history_btn.setCursor(Qt.PointingHandCursor)
        self.history_btn.setToolTip("Recent chats (All agents)")
        self.history_btn.clicked.connect(self._open_history_menu)
        hl.addWidget(self.history_btn)

        self.expand_btn = QPushButton()
        self.expand_btn.setObjectName("IconBtn")
        self.expand_btn.setIcon(make_icon("expand", "#A1A1AA", 14))
        self.expand_btn.setFixedSize(28, 28)
        self.expand_btn.setCursor(Qt.PointingHandCursor)
        self.expand_btn.setToolTip("Expand / compact window")
        self.expand_btn.clicked.connect(self._toggle_expand)
        hl.addWidget(self.expand_btn)

        self.more_btn = QPushButton()
        self.more_btn.setObjectName("IconBtn")
        self.more_btn.setIcon(make_icon("more", "#A1A1AA", 15))
        self.more_btn.setFixedSize(28, 28)
        self.more_btn.setCursor(Qt.PointingHandCursor)
        self.more_btn.setToolTip("Settings & options")
        self.more_btn.clicked.connect(self._open_menu)
        hl.addWidget(self.more_btn)

        close_btn = QPushButton()
        close_btn.setObjectName("IconBtn")
        close_btn.setIcon(make_icon("close", "#A1A1AA", 14))
        close_btn.setFixedSize(28, 28)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setToolTip("Hide (Esc)")
        close_btn.clicked.connect(self.hide)
        hl.addWidget(close_btn)

        self.header_bar.hide()
        root.addWidget(self.header_bar)

        # ── 2. Scrollable Multi-Turn Chat Canvas (Hidden until first message) ─
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setObjectName("ChatScroll")
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.chat_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        self.chat_canvas = QWidget()
        self.chat_layout = QVBoxLayout(self.chat_canvas)
        self.chat_layout.setContentsMargins(20, 14, 16, 12)
        self.chat_layout.setSpacing(6)
        self.chat_layout.addStretch(1)
        self.chat_scroll.setWidget(self.chat_canvas)
        self.chat_scroll.hide()
        root.addWidget(self.chat_scroll, stretch=1)

        # ── 3. Antigravity-Style Rounded Bottom Composer Card ─────────────────
        composer_wrap = QWidget()
        cw_layout = QVBoxLayout(composer_wrap)
        cw_layout.setContentsMargins(14, 10, 14, 12)
        cw_layout.setSpacing(0)

        self.composer = QFrame()
        self.composer.setObjectName("ComposerCard")
        cl = QVBoxLayout(self.composer)
        cl.setContentsMargins(14, 10, 10, 8)
        cl.setSpacing(6)

        # Attachment thumbnails + quick chips row (shown only when files attached)
        self.attach_container = QWidget()
        ac_layout = QVBoxLayout(self.attach_container)
        ac_layout.setContentsMargins(0, 0, 0, 4)
        ac_layout.setSpacing(6)

        self.attach_row = QHBoxLayout()
        self.attach_row.setContentsMargins(0, 0, 0, 0)
        self.attach_row.setSpacing(6)
        ac_layout.addLayout(self.attach_row)

        chips_row = QHBoxLayout()
        chips_row.setContentsMargins(0, 0, 0, 0)
        chips_row.setSpacing(6)
        for label, prompt in [
            ("Explain", "Explain what is shown here concisely."),
            ("Fix error", "Identify any error visible here and tell me how to fix it."),
            ("Extract text", "Extract the key text or code cleanly."),
            ("Summarize", "Summarize this concisely."),
        ]:
            chip = QPushButton(label)
            chip.setObjectName("ChipBtn")
            chip.setCursor(Qt.PointingHandCursor)
            chip.clicked.connect(lambda _=False, pr=prompt: self._quick_send(pr))
            chips_row.addWidget(chip)
        chips_row.addStretch(1)
        ac_layout.addLayout(chips_row)

        self.attach_container.hide()
        cl.addWidget(self.attach_container)

        # Multiline auto-growing input
        self.input_edit = ComposerEdit()
        self.input_edit.setObjectName("ComposerInput")
        self.input_edit.submit_requested.connect(self._emit_send)
        self.input_edit.files_pasted.connect(self._on_files_pasted)
        cl.addWidget(self.input_edit)

        # Bottom controls bar inside composer (EXACTLY like Antigravity 2.0!)
        ctrl_row = QHBoxLayout()
        ctrl_row.setContentsMargins(0, 2, 0, 0)
        ctrl_row.setSpacing(4)

        self.plus_btn = QPushButton()
        self.plus_btn.setObjectName("IconBtn")
        self.plus_btn.setIcon(make_icon("plus", "#A1A1AA", 16))
        self.plus_btn.setFixedSize(28, 28)
        self.plus_btn.setCursor(Qt.PointingHandCursor)
        self.plus_btn.setToolTip("Attach image, file, or full-screen capture")
        self.plus_btn.clicked.connect(self._open_attach_menu)
        ctrl_row.addWidget(self.plus_btn)

        self.adapter_btn = QPushButton()
        self.adapter_btn.setObjectName("GhostPicker")
        self.adapter_btn.setCursor(Qt.PointingHandCursor)
        self.adapter_btn.setToolTip("Switch AI Engine (Antigravity / Claude Code / Codex / Ollama)")
        self.adapter_btn.clicked.connect(self._open_adapter_menu)
        self._refresh_adapter_button()
        ctrl_row.addWidget(self.adapter_btn)

        self.model_btn = QPushButton()
        self.model_btn.setObjectName("GhostPicker")
        self.model_btn.setCursor(Qt.PointingHandCursor)
        self.model_btn.setToolTip("Switch model")
        self.model_btn.clicked.connect(self._open_model_menu)
        self._refresh_model_button()
        ctrl_row.addWidget(self.model_btn)

        ctrl_row.addStretch(1)

        # Quick History & More buttons when compact header is hidden
        self.compact_hist_btn = QPushButton()
        self.compact_hist_btn.setObjectName("IconBtn")
        self.compact_hist_btn.setIcon(make_icon("history", "#A1A1AA", 15))
        self.compact_hist_btn.setFixedSize(28, 28)
        self.compact_hist_btn.setCursor(Qt.PointingHandCursor)
        self.compact_hist_btn.setToolTip("Recent chats (All agents)")
        self.compact_hist_btn.clicked.connect(self._open_history_menu)
        ctrl_row.addWidget(self.compact_hist_btn)

        self.snip_btn = QPushButton()
        self.snip_btn.setObjectName("IconBtn")
        self.snip_btn.setIcon(make_icon("snip", "#A1A1AA", 15))
        self.snip_btn.setFixedSize(28, 28)
        self.snip_btn.setCursor(Qt.PointingHandCursor)
        self.snip_btn.setToolTip("Snip screen (Ctrl+Shift+S)")
        self.snip_btn.clicked.connect(self.snip_requested.emit)
        ctrl_row.addWidget(self.snip_btn)

        self.rec_btn = QPushButton()
        self.rec_btn.setObjectName("IconBtn")
        self.rec_btn.setIcon(make_icon("record", "#A1A1AA", 15))
        self.rec_btn.setFixedSize(28, 28)
        self.rec_btn.setCursor(Qt.PointingHandCursor)
        self.rec_btn.setToolTip("Record screen (Ctrl+Shift+R)")
        self.rec_btn.clicked.connect(self.record_requested.emit)
        ctrl_row.addWidget(self.rec_btn)

        self.compact_more_btn = QPushButton()
        self.compact_more_btn.setObjectName("IconBtn")
        self.compact_more_btn.setIcon(make_icon("more", "#A1A1AA", 15))
        self.compact_more_btn.setFixedSize(26, 28)
        self.compact_more_btn.setCursor(Qt.PointingHandCursor)
        self.compact_more_btn.setToolTip("Settings & options")
        self.compact_more_btn.clicked.connect(self._open_menu)
        ctrl_row.addWidget(self.compact_more_btn)

        self.dictate_lbl = QLabel("")
        self.dictate_lbl.setStyleSheet(
            "color: #F87171; font-size: 11px; font-weight: 600; padding-right: 4px; background: transparent;"
        )
        self.dictate_lbl.hide()
        ctrl_row.addWidget(self.dictate_lbl)

        self.mic_btn = QPushButton()
        self.mic_btn.setObjectName("IconBtn")
        self.mic_btn.setIcon(make_icon("mic", "#A1A1AA", 16))
        self.mic_btn.setIconSize(QSize(16, 16))
        self.mic_btn.setFixedSize(28, 28)
        self.mic_btn.setCursor(Qt.PointingHandCursor)
        self.mic_btn.setToolTip("Start / stop live voice dictation (Ctrl+Shift+D)")
        self.mic_btn.clicked.connect(self.dictate_requested.emit)
        ctrl_row.addWidget(self.mic_btn)

        self.send_btn = QPushButton()
        self.send_btn.setObjectName("SendBtn")
        self.send_btn.setIcon(make_icon("arrow_right", "#141414", 15))
        self.send_btn.setIconSize(QSize(15, 15))
        self.send_btn.setFixedSize(28, 28)
        self.send_btn.setCursor(Qt.PointingHandCursor)
        self.send_btn.setToolTip("Send (Enter)")
        self.send_btn.clicked.connect(self._emit_send)
        ctrl_row.addWidget(self.send_btn)

        cl.addLayout(ctrl_row)
        cw_layout.addWidget(self.composer)

        # Tiny subtle resize grip tucked cleanly at bottom-right
        grip_row = QHBoxLayout()
        grip_row.setContentsMargins(0, 0, 0, 0)
        grip_row.addStretch(1)
        grip = QSizeGrip(self)
        grip.setFixedSize(12, 8)
        grip.setCursor(Qt.SizeFDiagCursor)
        grip.setToolTip("Drag any edge or corner to resize")
        grip.setStyleSheet("QSizeGrip { background: transparent; }")
        grip_row.addWidget(grip)
        cw_layout.addLayout(grip_row)

        root.addWidget(composer_wrap)

        self.setMinimumWidth(480)
        self.setMaximumWidth(1200)
        self.setMinimumHeight(118)
        self._apply_compact_size()
        self._position_initial()

    # ── Engines & Models ──────────────────────────────────────────────────────

    def set_available_adapters(self, adapters: list[tuple[str, str]]) -> None:
        if adapters:
            self._adapters = adapters
            self._refresh_adapter_button()

    def set_current_adapter(self, adapter_id: str) -> None:
        self._current_adapter = adapter_id
        self._refresh_adapter_button()

    def _adapter_display_name(self, adapter_id: str) -> str:
        for aid, label in self._adapters:
            if aid == adapter_id:
                return label
        return adapter_id or "Engine"

    def _refresh_adapter_button(self) -> None:
        self.adapter_btn.setText(f"{self._adapter_display_name(self._current_adapter)} ⌄")

    def _open_adapter_menu(self) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(THEME_STYLE)
        for aid, label in self._adapters:
            act = QAction(label, menu)
            act.setCheckable(True)
            act.setChecked(aid == self._current_adapter)
            act.triggered.connect(lambda _=False, a=aid: self._choose_adapter(a))
            menu.addAction(act)
        menu.exec(self.adapter_btn.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 4)))

    def _choose_adapter(self, adapter_id: str) -> None:
        self._current_adapter = adapter_id
        self._refresh_adapter_button()
        self.adapter_selected.emit(adapter_id)

    def set_available_models(self, models: list[tuple[str, str]]) -> None:
        if models:
            self._models = models
            self._refresh_model_button()

    def set_current_model(self, model_id: str) -> None:
        self._current_model = model_id
        self._refresh_model_button()

    def _model_display_name(self, model_id: str) -> str:
        for mid, label in self._models:
            if mid == model_id:
                return label
        return model_id or "Default (Auto)"

    def _refresh_model_button(self) -> None:
        label = self._model_display_name(self._current_model)
        if len(label) > 24:
            label = label[:22] + "…"
        self.model_btn.setText(f"{label} ⌄")

    def _open_model_menu(self) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(THEME_STYLE)
        for mid, label in self._models:
            act = QAction(label, menu)
            act.setCheckable(True)
            act.setChecked(mid == self._current_model)
            act.triggered.connect(lambda _=False, m=mid: self._choose_model(m))
            menu.addAction(act)
        menu.exec(self.model_btn.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 4)))

    def _choose_model(self, model_id: str) -> None:
        self._current_model = model_id
        self._refresh_model_button()
        self.model_selected.emit(model_id)

    # ── Positioning, Expanding, Drag & 8-Way Resize ───────────────────────────

    def _apply_compact_size(self) -> None:
        if self._has_messages:
            self.header_bar.show()
            self.chat_scroll.show()
            self.compact_hist_btn.hide()
            self.compact_more_btn.hide()
            if not self._user_resized:
                w = (self.EXPANDED_WIDTH if self._expanded else self.COMPACT_WIDTH) + 28
                h = self.EXPANDED_HEIGHT if self._expanded else self.CHAT_HEIGHT
                self._resize_anchored_bottom(w, h)
        else:
            self.header_bar.hide()
            self.chat_scroll.hide()
            self.compact_hist_btn.show()
            self.compact_more_btn.show()
            h = 190 if self.attach_container.isVisible() else 132
            self._resize_anchored_bottom(self.COMPACT_WIDTH + 28, h)

    def _resize_anchored_bottom(self, w: int, h: int) -> None:
        screen = QGuiApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None
        if avail:
            w = min(w, avail.width() - 32)
            h = min(h, avail.height() - 48)
        old_bottom = self.y() + self.height()
        old_cx = self.x() + self.width() // 2
        self.resize(w, h)
        if avail and self.isVisible():
            nx = min(max(avail.left() + 12, old_cx - w // 2), avail.right() - w - 12)
            ny = max(avail.top() + 16, min(avail.bottom() - h - 16, old_bottom - h))
            self.move(nx, ny)

    def _position_initial(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if not screen:
            return
        avail = screen.availableGeometry()
        x = avail.center().x() - self.width() // 2
        y = avail.bottom() - self.height() - 46
        self.move(x, y)

    def _toggle_expand(self) -> None:
        self._expanded = not self._expanded
        self._user_resized = False
        self.expand_btn.setIcon(
            make_icon("collapse" if self._expanded else "expand", "#A1A1AA", 14)
        )
        self._apply_compact_size()

    def _hit_test_edge(self, pos_in_shell: QPoint) -> str | None:
        margin = 8
        w, h = self.shell.width(), self.shell.height()
        left = pos_in_shell.x() <= margin
        right = pos_in_shell.x() >= w - margin
        top = pos_in_shell.y() <= margin
        bottom = pos_in_shell.y() >= h - margin
        edge = ("t" if top else ("b" if bottom else "")) + ("l" if left else ("r" if right else ""))
        return edge or None

    def _cursor_for_edge(self, edge: str | None) -> Qt.CursorShape:
        return {
            "l": Qt.SizeHorCursor,
            "r": Qt.SizeHorCursor,
            "t": Qt.SizeVerCursor,
            "b": Qt.SizeVerCursor,
            "tl": Qt.SizeFDiagCursor,
            "br": Qt.SizeFDiagCursor,
            "tr": Qt.SizeBDiagCursor,
            "bl": Qt.SizeBDiagCursor,
        }.get(edge or "", Qt.ArrowCursor)

    def eventFilter(self, obj, event) -> bool:  # type: ignore[override]
        if obj in (getattr(self, "shell", None), getattr(self, "header_bar", None)):
            etype = event.type()
            if etype == QEvent.MouseMove and not (event.buttons() & Qt.LeftButton):
                pos_shell = (
                    event.position().toPoint()
                    if obj is self.shell
                    else obj.mapTo(self.shell, event.position().toPoint())
                )
                edge = self._hit_test_edge(pos_shell)
                obj.setCursor(self._cursor_for_edge(edge))
            elif etype == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                pos_shell = (
                    event.position().toPoint()
                    if obj is self.shell
                    else obj.mapTo(self.shell, event.position().toPoint())
                )
                edge = self._hit_test_edge(pos_shell)
                if edge:
                    self._resize_edge = edge
                    self._resize_start_pos = event.globalPosition().toPoint()
                    self._resize_start_geo = self.geometry()
                    self._user_resized = True
                    return True
                self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return True
            elif etype == QEvent.MouseMove and (event.buttons() & Qt.LeftButton):
                gpos = event.globalPosition().toPoint()
                if self._resize_edge and self._resize_start_pos and self._resize_start_geo:
                    dx = gpos.x() - self._resize_start_pos.x()
                    dy = gpos.y() - self._resize_start_pos.y()
                    g = self._resize_start_geo
                    x, y, w, h = g.x(), g.y(), g.width(), g.height()
                    min_w, max_w = self.minimumWidth(), self.maximumWidth()
                    min_h, max_h = 128, 960
                    if "r" in self._resize_edge:
                        w = max(min_w, min(max_w, w + dx))
                    if "l" in self._resize_edge:
                        nw = max(min_w, min(max_w, w - dx))
                        x += w - nw
                        w = nw
                    if "b" in self._resize_edge:
                        h = max(min_h, min(max_h, h + dy))
                    if "t" in self._resize_edge:
                        nh = max(min_h, min(max_h, h - dy))
                        y += h - nh
                        h = nh
                    self.setGeometry(x, y, w, h)
                    return True
                if self._drag_offset is not None:
                    self.move(gpos - self._drag_offset)
                    return True
            elif etype == QEvent.MouseButtonRelease:
                self._resize_edge = None
                self._drag_offset = None
        return super().eventFilter(obj, event)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        exclude_window_from_capture(self)

    def summon(self) -> None:
        if not self.isVisible():
            self._apply_compact_size()
            self._position_initial()
        self.show()
        exclude_window_from_capture(self)
        self.raise_()
        self.activateWindow()
        self.input_edit.setFocus()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # type: ignore[override]
        if event.key() == Qt.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event) -> None:  # type: ignore[override]
        if event.type() == QEvent.ActivationChange and not self.isActiveWindow():
            if not self._busy and not self._dictating and not self._attachments and not self._has_messages and QApplication.activePopupWidget() is None:
                QTimer.singleShot(90, self._hide_if_unfocused)
        super().changeEvent(event)

    def _hide_if_unfocused(self) -> None:
        if (
            not self.isActiveWindow()
            and not self._busy
            and not self._dictating
            and not self._has_messages
            and QApplication.activePopupWidget() is None
        ):
            self.hide()

    # ── Drag-and-Drop & Attachments ───────────────────────────────────────────

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # type: ignore[override]
        if event.mimeData().hasUrls() or event.mimeData().hasImage():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # type: ignore[override]
        mime = event.mimeData()
        if mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile() and Path(url.toLocalFile()).is_file():
                    self.add_attachment(url.toLocalFile())
            event.acceptProposedAction()
        elif mime.hasImage():
            img = QImage(mime.imageData())
            if not img.isNull():
                self.add_attachment(str(save_clipboard_image(img)))
                event.acceptProposedAction()

    def _on_files_pasted(self, paths: list[str]) -> None:
        for p in paths:
            self.add_attachment(p)

    def _pick_file(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Attach Image, Video, or File",
            str(CAPTURES_DIR),
            "Media & Files (*.png *.jpg *.jpeg *.webp *.gif *.mp4 *.mov *.pdf *.txt *.md *.py *.json);;All Files (*)",
        )
        for fp in files:
            self.add_attachment(fp)

    def add_attachment(self, file_path: str) -> None:
        if file_path not in self._attachments:
            self._attachments.append(file_path)
            self._refresh_attachments()

    def clear_attachments(self) -> None:
        self._attachments.clear()
        self._refresh_attachments()

    def _remove_attachment(self, file_path: str) -> None:
        if file_path in self._attachments:
            self._attachments.remove(file_path)
            self._refresh_attachments()

    def _refresh_attachments(self) -> None:
        while self.attach_row.count():
            item = self.attach_row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        if not self._attachments:
            self.attach_container.hide()
            if not self._has_messages:
                self._apply_compact_size()
            return

        for fp in self._attachments:
            p = Path(fp)
            pill = QFrame()
            pill.setStyleSheet(
                "QFrame { background-color: #262629; border: 1px solid #35353B; border-radius: 9px; }"
            )
            pl = QHBoxLayout(pill)
            pl.setContentsMargins(6, 4, 6, 4)
            pl.setSpacing(6)

            if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"):
                thumb = QLabel()
                pix = QPixmap(str(p)).scaled(QSize(34, 24), Qt.KeepAspectRatio, Qt.SmoothTransformation)
                thumb.setPixmap(pix)
                pl.addWidget(thumb)

            short_name = p.name if len(p.name) <= 22 else p.name[:19] + "…"
            lbl = QLabel(short_name)
            lbl.setStyleSheet("color: #E4E4E7; font-size: 11px; background: transparent;")
            lbl.setToolTip(str(p))
            pl.addWidget(lbl)

            rm = QPushButton()
            rm.setIcon(make_icon("close", "#A1A1AA", 12))
            rm.setFixedSize(16, 16)
            rm.setStyleSheet("QPushButton { background: transparent; border: none; }")
            rm.setCursor(Qt.PointingHandCursor)
            rm.clicked.connect(lambda _=False, f=fp: self._remove_attachment(f))
            pl.addWidget(rm)
            self.attach_row.addWidget(pill)

        self.attach_row.addStretch(1)
        self.attach_container.show()
        if not self._has_messages:
            self._apply_compact_size()

    # ── Menus ─────────────────────────────────────────────────────────────────

    def set_recent_chats(self, chats: list[dict]) -> None:
        self._recent_chats = list(chats)

    def _open_attach_menu(self) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(THEME_STYLE)
        menu.addAction("Attach image / file…", self._pick_file)
        menu.addAction("Smart Snip — Hover window or drag  (Ctrl+Shift+S)", self.snip_requested.emit)
        menu.addAction("Full-screen capture (TARA hidden)", self.fullscreen_requested.emit)

        win_sub = menu.addMenu("Capture open window")
        open_wins = list_capturable_windows(limit=16, include_minimized=True)
        if not open_wins:
            none_act = QAction("(No other open windows detected)", win_sub)
            none_act.setEnabled(False)
            win_sub.addAction(none_act)
        else:
            for w in open_wins:
                proc = (w.get("process") or "").replace(".exe", "")
                title = (w.get("title") or "").replace("\n", " ").strip()
                if len(title) > 38:
                    title = title[:35] + "…"
                label = f"[{proc}]  {title}" if proc else title
                hwnd = int(w["hwnd"])
                win_sub.addAction(label, lambda _=False, h=hwnd: self.window_capture_requested.emit(h))

        menu.addSeparator()
        menu.addAction("Record screen  (Ctrl+Shift+R)", self.record_requested.emit)
        menu.exec(self.plus_btn.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 4)))

    def _open_history_menu(self) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(THEME_STYLE)
        if not self._recent_chats:
            empty = QAction("(No saved chats yet)", menu)
            empty.setEnabled(False)
            menu.addAction(empty)
        else:
            badge_map = {
                "tara-shell": "TARA",
                "antigravity": "AGY",
                "claude-code": "Claude",
                "codex": "Codex",
            }
            for item in self._recent_chats[:18]:
                cid = item.get("conversation_id", "")
                src = badge_map.get(item.get("source", ""), item.get("source", "Chat"))
                title = (item.get("title") or cid[:10]).replace("\n", " ").strip()
                if len(title) > 40:
                    title = title[:37] + "…"
                act = QAction(f"[{src}]  {title}", menu)
                act.triggered.connect(lambda _=False, c=cid: self.resume_chat_requested.emit(c))
                menu.addAction(act)
        anchor = self.history_btn if self.header_bar.isVisible() else self.compact_hist_btn
        pos = (
            anchor.mapToGlobal(QPoint(0, anchor.height() + 4))
            if self.header_bar.isVisible()
            else anchor.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 4))
        )
        menu.exec(pos)

    def _open_menu(self) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(THEME_STYLE)
        menu.addAction("New conversation", self._clear_session)
        menu.addAction("Open captures folder", self._open_captures)
        menu.addSeparator()
        menu.addAction("Show / hide floating orb", self.toggle_orb_requested.emit)
        wake_state = "On" if self._wake_enabled else "Off"
        menu.addAction(
            f'Wake word ("{self._wake_phrase}"): {wake_state}',
            self.toggle_wake_requested.emit,
        )
        menu.addAction("Voiceprint Enrollment…", self.voice_enroll_requested.emit)
        menu.addAction("Settings…", self.settings_requested.emit)
        menu.addSeparator()
        menu.addAction("Quit TARA", self.quit_requested.emit)
        anchor = self.more_btn if self.header_bar.isVisible() else self.compact_more_btn
        pos = (
            anchor.mapToGlobal(QPoint(0, anchor.height() + 4))
            if self.header_bar.isVisible()
            else anchor.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 4))
        )
        menu.exec(pos)

    def _open_captures(self) -> None:
        CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(str(CAPTURES_DIR))

    # ── Chat Canvas Helpers ───────────────────────────────────────────────────

    def _clear_canvas_widgets(self) -> None:
        while self.chat_layout.count() > 1:
            item = self.chat_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._live_assistant = None

    def _add_canvas_widget(self, w: QWidget) -> None:
        # Insert before trailing stretch
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, w)
        QTimer.singleShot(25, self._scroll_to_bottom)

    def _scroll_to_bottom(self) -> None:
        sb = self.chat_scroll.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _clear_session(self) -> None:
        self._clear_canvas_widgets()
        self._has_messages = False
        self._stream_text = ""
        self._thinking_notes = []
        self._tool_steps = []
        self._expanded = False
        self._user_resized = False
        self.title_lbl.setText("New Conversation")
        self.status_badge.setText("")
        self.expand_btn.setIcon(make_icon("expand", "#A1A1AA", 14))
        self.clear_attachments()
        self.new_session_requested.emit()
        self._apply_compact_size()

    def load_conversation_thread(self, title: str, source: str, turns: list[dict]) -> None:
        self._clear_canvas_widgets()
        self._has_messages = True
        short_title = title.replace("\n", " ").strip()
        self.title_lbl.setText(short_title[:44] + ("…" if len(short_title) > 44 else ""))

        for t in turns:
            role = t.get("role", "assistant")
            content = t.get("content") or ""
            if role == "user":
                self._add_canvas_widget(UserBubble(content, t.get("attachments") or []))
            else:
                tools = [
                    {"step_index": i, "state": "DONE", "tool_name": tn, "summary": "", "duration": 0.0}
                    for i, tn in enumerate(t.get("tools") or [])
                ]
                ts_short = (t.get("ts") or "")[11:16]
                self._add_canvas_widget(
                    AssistantMessage(
                        initial_md=content,
                        tools=tools,
                        timestamp_label=ts_short,
                    )
                )

        self._apply_compact_size()
        self.summon()
        QTimer.singleShot(60, self._scroll_to_bottom)

    # ── Sending & Live Streaming ──────────────────────────────────────────────

    def _quick_send(self, prompt: str) -> None:
        self.input_edit.setPlainText(prompt)
        self._emit_send()

    def _emit_send(self) -> None:
        if self._busy:
            return
        text = self.input_edit.toPlainText().strip()
        if not text and not self._attachments:
            return

        attachments = list(self._attachments)
        self.input_edit.clear()
        self.clear_attachments()

        if not self._has_messages:
            self._has_messages = True
            first_line = (text.splitlines()[0] if text else "Screen Capture").strip()
            self.title_lbl.setText(first_line[:44] + ("…" if len(first_line) > 44 else ""))
            self._apply_compact_size()

        self._add_canvas_widget(UserBubble(text or "(Attached media)", attachments))

        self._stream_text = ""
        self._thinking_notes = []
        self._tool_steps = []
        self._live_assistant = AssistantMessage(initial_md="")
        self._live_assistant.set_markdown("", finished=False)
        self._add_canvas_widget(self._live_assistant)

        self.status_badge.setText("Thinking…")
        self.send_requested.emit(text, attachments)

    def set_status(self, state: str, message: str) -> None:
        self._busy = state == "busy"
        self.send_btn.setEnabled(not self._busy)
        self.status_badge.setText(message if state != "ready" else "")
        spark_col = "#F3B082" if state != "error" else "#F87171"
        self.spark_lbl.setPixmap(make_icon("spark", spark_col, 16).pixmap(16, 16))

    def set_recording(self, active: bool) -> None:
        self._recording = active
        if active:
            self.rec_btn.setIcon(make_icon("stop", "#EF4444", 15))
            self.rec_btn.setToolTip("Stop recording (Ctrl+Shift+R)")
        else:
            self.rec_btn.setIcon(make_icon("record", "#A1A1AA", 15))
            self.rec_btn.setToolTip("Record screen (Ctrl+Shift+R)")

    def set_wake_state(self, enabled: bool, phrase: str = "Hey TARA") -> None:
        self._wake_enabled = bool(enabled)
        self._wake_phrase = (phrase or "Hey TARA").strip()

    def set_dictation_state(self, state: str, label: str) -> None:
        if state == "listening":
            was_active = self._dictating and self._dictate_timer.isActive()
            self._dictating = True
            self._dictate_filtered = False
            if not was_active:
                self._dictate_seconds = 0
                self._dictate_timer.start()
            self.mic_btn.setIcon(make_icon("stop", "#EF4444", 15))
            self.mic_btn.setStyleSheet(
                "QPushButton { background-color: rgba(239, 68, 68, 45); "
                "border: 1px solid rgba(248, 113, 113, 140); border-radius: 14px; }"
            )
            self.dictate_lbl.setStyleSheet(
                "color: #F87171; font-size: 11px; font-weight: 600; padding-right: 4px; background: transparent;"
            )
            m, s = divmod(self._dictate_seconds, 60)
            self.dictate_lbl.setText(f"● {m:02d}:{s:02d}")
            self.dictate_lbl.show()
        elif state == "filtered":
            self._dictating = True
            self._dictate_filtered = True
            self.dictate_lbl.setStyleSheet(
                "color: #D4A373; font-size: 11px; font-weight: 500; padding-right: 4px; background: transparent;"
            )
            m, s = divmod(self._dictate_seconds, 60)
            self.dictate_lbl.setText(f"● {m:02d}:{s:02d} · {label or 'bg ignored'}")
            self.dictate_lbl.show()
        elif state in ("loading", "finalizing"):
            self._dictating = True
            self._dictate_filtered = False
            self._dictate_timer.stop()
            self.mic_btn.setIcon(make_icon("mic", "#F3B082", 16))
            self.mic_btn.setStyleSheet("")
            self.dictate_lbl.setText(label or "Working…")
            self.dictate_lbl.setStyleSheet(
                "color: #F3B082; font-size: 11px; font-weight: 500; padding-right: 4px; background: transparent;"
            )
            self.dictate_lbl.show()
        else:
            self._dictating = False
            self._dictate_filtered = False
            self._dictate_timer.stop()
            self.mic_btn.setIcon(make_icon("mic", "#A1A1AA", 16))
            self.mic_btn.setStyleSheet("")
            self.dictate_lbl.hide()
            self.dictate_lbl.setStyleSheet(
                "color: #F87171; font-size: 11px; font-weight: 600; padding-right: 4px; background: transparent;"
            )

    def _tick_dictate(self) -> None:
        self._dictate_seconds += 1
        m, s = divmod(self._dictate_seconds, 60)
        if getattr(self, "_dictate_filtered", False):
            self.dictate_lbl.setText(f"● {m:02d}:{s:02d} · bg ignored")
        else:
            self.dictate_lbl.setText(f"● {m:02d}:{s:02d}")

    def set_dictated_text(self, text: str) -> None:
        self.input_edit.setPlainText(text)
        cursor = self.input_edit.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.input_edit.setTextCursor(cursor)
        self.input_edit.setFocus()

    def _ensure_live_assistant(self) -> AssistantMessage:
        if not self._has_messages:
            self._has_messages = True
            self._apply_compact_size()
        if self._live_assistant is None:
            self._live_assistant = AssistantMessage(initial_md="")
            self._add_canvas_widget(self._live_assistant)
        return self._live_assistant

    def on_thinking_event(self, tokens: int, duration: float) -> None:
        note = f"Thought for {duration:.1f}s ({tokens} tokens)" if duration > 0 else f"Thought ({tokens} tokens)"
        self._thinking_notes.append(note)
        msg = self._ensure_live_assistant()
        msg.update_activity(self._thinking_notes, self._tool_steps)
        QTimer.singleShot(20, self._scroll_to_bottom)

    def on_tool_event(self, evt: dict) -> None:
        step_idx = evt.get("step_index")
        updated = False
        for i, existing in enumerate(self._tool_steps):
            if existing.get("step_index") == step_idx:
                self._tool_steps[i] = evt
                updated = True
                break
        if not updated:
            self._tool_steps.append(evt)

        tname = evt.get("tool_name", "tool")
        state = evt.get("state", "ACTIVE")
        self.status_badge.setText(f"Running {tname}…" if state != "DONE" else "")
        msg = self._ensure_live_assistant()
        msg.update_activity(self._thinking_notes, self._tool_steps)
        QTimer.singleShot(20, self._scroll_to_bottom)

    def append_token(self, token: str) -> None:
        self._stream_text += token
        msg = self._ensure_live_assistant()
        msg.set_markdown(self._stream_text, finished=False)
        QTimer.singleShot(15, self._scroll_to_bottom)

    def finish_response(self, full_text: str) -> None:
        final = full_text or self._stream_text
        msg = self._ensure_live_assistant()
        if self._thinking_notes or self._tool_steps:
            msg.update_activity(self._thinking_notes, self._tool_steps)
        msg.set_markdown(final, finished=True)
        self._live_assistant = None
        self._stream_text = ""
        self._thinking_notes = []
        self._tool_steps = []
        self.status_badge.setText("")
        QTimer.singleShot(30, self._scroll_to_bottom)

    def show_error(self, message: str) -> None:
        msg = self._ensure_live_assistant()
        msg.set_markdown(f"**Error**\n\n{message}", finished=True)
        self._live_assistant = None
        self._stream_text = ""
        self.status_badge.setText("Error")
        QTimer.singleShot(30, self._scroll_to_bottom)


class SettingsDialog(QDialog):
    """Warm charcoal Settings dialog for Project TARA."""

    login_requested = Signal()
    edit_persona_requested = Signal()

    def __init__(
        self,
        config: TaraConfig,
        adapters: list[tuple[str, str]] | None = None,
        models: list[tuple[str, str]] | None = None,
        voiceprint: VoiceprintManager | None = None,
        cleaner: AudioCleaner | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Project TARA — Settings")
        self.setMinimumWidth(520)
        self.resize(540, 620)
        self._voiceprint = voiceprint or VoiceprintManager()
        self._cleaner = cleaner or AudioCleaner(enable_neural=True)
        self.setStyleSheet(
            "QDialog { background-color: #141414; color: #E4E4E7; "
            "font-family: 'Segoe UI Variable', 'Segoe UI', sans-serif; }"
            "QLabel { color: #A1A1AA; font-size: 12px; }"
            "QLineEdit, QComboBox, QSpinBox { background-color: #1C1C1F; color: #F4F4F5; "
            "border: 1px solid #2E2E34; border-radius: 8px; padding: 6px 8px; }"
            "QCheckBox { color: #E4E4E7; font-size: 12px; }"
            "QPushButton { background-color: #242429; color: #F4F4F5; "
            "border: 1px solid #35353C; border-radius: 8px; padding: 6px 12px; }"
            "QPushButton:hover { background-color: #2E2E35; }"
            "QScrollArea { background: transparent; border: none; }"
        )
        self._config = config

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll_body = QWidget()
        scroll_body.setStyleSheet("background: transparent;")
        form = QFormLayout(scroll_body)
        form.setContentsMargins(2, 2, 8, 2)
        form.setSpacing(8)
        scroll.setWidget(scroll_body)
        layout.addWidget(scroll, stretch=1)

        self.adapter_combo = QComboBox()
        for aid, label in (adapters or [("agy", "Antigravity")]):
            self.adapter_combo.addItem(label, aid)
        eidx = self.adapter_combo.findData(config.active_adapter)
        if eidx >= 0:
            self.adapter_combo.setCurrentIndex(eidx)
        form.addRow("AI Engine:", self.adapter_combo)

        ws_row = QHBoxLayout()
        self.workspace_edit = QLineEdit(config.workspace_dir)
        browse_btn = QPushButton("Browse")
        browse_btn.clicked.connect(self._browse_workspace)
        ws_row.addWidget(self.workspace_edit)
        ws_row.addWidget(browse_btn)
        form.addRow("Workspace:", ws_row)

        brain_row = QHBoxLayout()
        self.brain_edit = QLineEdit(config.brain_root)
        brain_btn = QPushButton("Browse")
        brain_btn.clicked.connect(self._browse_brain)
        brain_row.addWidget(self.brain_edit)
        brain_row.addWidget(brain_btn)
        form.addRow("Brain Folder:", brain_row)

        self.model_combo = QComboBox()
        for mid, label in (models or FALLBACK_MODELS):
            self.model_combo.addItem(label, mid)
        midx = self.model_combo.findData(config.model)
        if midx >= 0:
            self.model_combo.setCurrentIndex(midx)
        form.addRow("Model:", self.model_combo)

        self.mode_combo = QComboBox()
        for val, label in [
            ("auto", "Auto (full tools enabled)"),
            ("accept-edits", "Accept edits (balanced)"),
            ("plan", "Plan (read-only)"),
        ]:
            self.mode_combo.addItem(label, val)
        idx = self.mode_combo.findData(config.agent_mode)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)
        form.addRow("Agent Mode:", self.mode_combo)

        self.effort_combo = QComboBox()
        for val, label in [
            ("low", "Low (Fastest — Recommended)"),
            ("none", "None (Instant, No Thinking)"),
            ("medium", "Medium (Balanced)"),
            ("high", "High (Deep Reasoning)"),
        ]:
            self.effort_combo.addItem(label, val)
        eff_idx = self.effort_combo.findData(config.reasoning_effort)
        if eff_idx >= 0:
            self.effort_combo.setCurrentIndex(eff_idx)
        form.addRow("Reasoning Effort:", self.effort_combo)

        self.orb_check = QCheckBox("Show tiny floating spark orb (otherwise hotkey/tray only)")
        self.orb_check.setChecked(config.show_floating_orb)
        form.addRow("", self.orb_check)

        self.startup_check = QCheckBox("Launch automatically when Windows starts")
        self.startup_check.setChecked(is_startup_enabled())
        form.addRow("", self.startup_check)

        self.audio_check = QCheckBox("Include microphone audio in screen recordings")
        self.audio_check.setChecked(config.record_audio)
        form.addRow("", self.audio_check)

        self.audio_combo = QComboBox()
        self.audio_combo.addItem("(None)", "")
        for dev in list_audio_devices():
            self.audio_combo.addItem(dev, dev)
        if config.audio_device:
            aidx = self.audio_combo.findData(config.audio_device)
            if aidx >= 0:
                self.audio_combo.setCurrentIndex(aidx)
        form.addRow("Microphone:", self.audio_combo)

        self.fps_spin = QSpinBox()
        self.fps_spin.setRange(5, 30)
        self.fps_spin.setValue(config.recording_fps)
        form.addRow("Recording FPS:", self.fps_spin)

        self.stt_combo = QComboBox()
        for mid, label in WHISPER_MODELS:
            self.stt_combo.addItem(label, mid)
        sidx = self.stt_combo.findData(config.stt_model)
        if sidx >= 0:
            self.stt_combo.setCurrentIndex(sidx)
        form.addRow("Dictation Model:", self.stt_combo)

        self.prewarm_check = QCheckBox("Pre-warm Whisper on startup (instant 0ms mic start)")
        self.prewarm_check.setChecked(config.prewarm_stt)
        form.addRow("", self.prewarm_check)

        self.voice_clean_check = QCheckBox("Clean & enhance mic audio (GTCRN denoiser + voice leveling)")
        self.voice_clean_check.setChecked(config.voice_clean_enabled)
        form.addRow("", self.voice_clean_check)

        self.voiceprint_check = QCheckBox("Voiceprint Lock — transcribe only my enrolled voice")
        self.voiceprint_check.setChecked(config.voiceprint_enabled)
        form.addRow("", self.voiceprint_check)

        vp_thresh_row = QHBoxLayout()
        self.vp_slider = QSlider(Qt.Horizontal)
        self.vp_slider.setRange(35, 80)
        self.vp_slider.setValue(int(round(config.voiceprint_threshold * 100)))
        self.vp_val_lbl = QLabel(f"{self.vp_slider.value() / 100:.2f}")
        self.vp_val_lbl.setMinimumWidth(34)
        self.vp_slider.valueChanged.connect(
            lambda v: self.vp_val_lbl.setText(f"{v / 100:.2f}")
        )
        vp_thresh_row.addWidget(self.vp_slider, stretch=1)
        vp_thresh_row.addWidget(self.vp_val_lbl)
        form.addRow("Voice Match Strictness:", vp_thresh_row)

        vp_btn_row = QHBoxLayout()
        self.vp_status_lbl = QLabel("")
        self.vp_enroll_btn = QPushButton("Enroll / Test Voice…")
        self.vp_enroll_btn.clicked.connect(self._open_voice_enroll)
        self.vp_clear_btn = QPushButton("Clear")
        self.vp_clear_btn.clicked.connect(self._clear_voiceprint)
        vp_btn_row.addWidget(self.vp_status_lbl, stretch=1)
        vp_btn_row.addWidget(self.vp_enroll_btn)
        vp_btn_row.addWidget(self.vp_clear_btn)
        form.addRow("Voiceprint:", vp_btn_row)
        self._refresh_voiceprint_status()

        # ── Always-On "Hey TARA!" Wake Word ───────────────────────────────────
        self.wake_check = QCheckBox('Enable "Hey TARA!" always-on wake word (voiceprint-gated)')
        self.wake_check.setChecked(config.wake_word_enabled)
        form.addRow("", self.wake_check)

        self.wake_phrase_edit = QLineEdit(config.wake_phrase or "Hey TARA")
        self.wake_phrase_edit.setPlaceholderText("Hey TARA")
        self.wake_phrase_edit.setToolTip(
            "English wake phrase (comma-separated aliases supported, e.g. 'Hey TARA, Hi TARA')"
        )
        form.addRow("Wake Phrase:", self.wake_phrase_edit)

        wake_thresh_row = QHBoxLayout()
        self.wake_slider = QSlider(Qt.Horizontal)
        self.wake_slider.setRange(10, 50)
        self.wake_slider.setValue(int(round(config.wake_threshold * 100)))
        self.wake_slider.setToolTip(
            "Lower = easier to trigger (0.15 Sensitive), Higher = stricter (0.35–0.45 Strict)"
        )
        self.wake_val_lbl = QLabel(f"{self.wake_slider.value() / 100:.2f}")
        self.wake_val_lbl.setMinimumWidth(34)
        self.wake_slider.valueChanged.connect(
            lambda v: self.wake_val_lbl.setText(f"{v / 100:.2f}")
        )
        wake_thresh_row.addWidget(self.wake_slider, stretch=1)
        wake_thresh_row.addWidget(self.wake_val_lbl)
        form.addRow("Wake Threshold:", wake_thresh_row)

        self.wake_auto_dictate_check = QCheckBox("Start live voice dictation automatically when woken")
        self.wake_auto_dictate_check.setChecked(config.wake_auto_dictate)
        form.addRow("", self.wake_auto_dictate_check)

        acct_row = QHBoxLayout()
        login_btn = QPushButton("Switch Antigravity Account…")
        login_btn.clicked.connect(self.login_requested.emit)
        persona_btn = QPushButton("Edit Persona.md…")
        persona_btn.clicked.connect(self.edit_persona_requested.emit)
        acct_row.addWidget(login_btn)
        acct_row.addWidget(persona_btn)
        acct_row.addStretch(1)
        layout.addLayout(acct_row)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _browse_workspace(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Select Workspace", self.workspace_edit.text() or str(Path.home())
        )
        if folder:
            self.workspace_edit.setText(folder)

    def _browse_brain(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Select Brain Folder", self.brain_edit.text() or str(Path.home())
        )
        if folder:
            self.brain_edit.setText(folder)

    def _refresh_voiceprint_status(self) -> None:
        if self._voiceprint.is_enrolled():
            meta = self._voiceprint.get_metadata()
            cons = meta.get("self_consistency")
            extra = f" ({int(cons * 100)}%)" if isinstance(cons, (int, float)) else ""
            self.vp_status_lbl.setText(f"✓ Enrolled{extra}")
            self.vp_status_lbl.setStyleSheet("color: #4ADE80; font-size: 12px; font-weight: 500;")
            self.vp_clear_btn.setEnabled(True)
        else:
            self.vp_status_lbl.setText("Not enrolled yet")
            self.vp_status_lbl.setStyleSheet("color: #A1A1AA; font-size: 12px;")
            self.vp_clear_btn.setEnabled(False)

    def _open_voice_enroll(self) -> None:
        dlg = VoiceEnrollDialog(
            voiceprint=self._voiceprint,
            cleaner=self._cleaner,
            threshold=self.vp_slider.value() / 100.0,
            parent=self,
        )
        dlg.exec()
        self._refresh_voiceprint_status()

    def _clear_voiceprint(self) -> None:
        self._voiceprint.clear()
        self._refresh_voiceprint_status()

    def build_config(self) -> TaraConfig:
        set_startup_enabled(self.startup_check.isChecked())
        return TaraConfig(
            brain_root=self.brain_edit.text().strip() or self._config.brain_root,
            agent_write_subdir=self._config.agent_write_subdir,
            db_path=self._config.db_path,
            active_adapter=str(self.adapter_combo.currentData() or self._config.active_adapter),
            agy_path=self._config.agy_path,
            model=str(self.model_combo.currentData() or ""),
            reasoning_effort=str(self.effort_combo.currentData() or "low"),
            ollama_url=self._config.ollama_url,
            workspace_dir=self.workspace_edit.text().strip(),
            agent_mode=str(self.mode_combo.currentData() or "auto"),
            show_floating_orb=self.orb_check.isChecked(),
            record_audio=self.audio_check.isChecked(),
            audio_device=str(self.audio_combo.currentData() or ""),
            recording_fps=self.fps_spin.value(),
            stt_model=str(self.stt_combo.currentData() or "large-v3-turbo"),
            prewarm_stt=self.prewarm_check.isChecked(),
            voice_clean_enabled=self.voice_clean_check.isChecked(),
            voiceprint_enabled=self.voiceprint_check.isChecked(),
            voiceprint_threshold=round(self.vp_slider.value() / 100.0, 2),
            wake_word_enabled=self.wake_check.isChecked(),
            wake_phrase=self.wake_phrase_edit.text().strip() or "Hey TARA",
            wake_threshold=round(self.wake_slider.value() / 100.0, 2),
            wake_auto_dictate=self.wake_auto_dictate_check.isChecked(),
            sync_antigravity_transcripts=self._config.sync_antigravity_transcripts,
            sync_claude_transcripts=self._config.sync_claude_transcripts,
            sync_codex_transcripts=self._config.sync_codex_transcripts,
            last_conversation_id=self._config.last_conversation_id,
        )
