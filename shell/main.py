"""Project TARA — Minimalist Desktop Shell with Multi-Agent Adapters & Event-Sourced Brain."""

from __future__ import annotations

import ctypes
import sys
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

_SHELL_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SHELL_DIR.parent
_BRAIN_DIR = _REPO_ROOT / "servers" / "brain-mcp"
for _p in (str(_REPO_ROOT), str(_SHELL_DIR), str(_BRAIN_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from adapters.adapter_registry import create_adapter, detect_available_adapters
from adapters.agy_adapter import FALLBACK_MODELS
from adapters.base import BaseAgentAdapter
from brain_service import BrainService, build_fallback_persona_context
from capture import (
    ScreenRecorder,
    SnipOverlay,
    capture_fullscreen,
    capture_window_hwnd,
)
from config import TaraConfig, load_config, save_config
from hotkeys import GlobalHotkeyManager
from ui_floating import (
    FloatingOrb,
    RecordingBadge,
    SettingsDialog,
    SpotlightWidget,
    _draw_spark,
)
from voice.dictator import RealtimeDictator
from voice.enroll_dialog import VoiceEnrollDialog
from voice.wake_word import WakeWordListener


def _build_tray_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("#111318"))
    p.setPen(QColor("#6366F1"))
    p.drawEllipse(4, 4, 56, 56)
    _draw_spark(p, 32.0, 32.0, 15.0, QColor("#F8FAFC"))
    p.end()
    return QIcon(pix)


class TaraApp:
    """Coordinates TARA's Spotlight HUD, floating orb, capture/recording, multi-agent adapters, and Brain."""

    def __init__(self, qt_app: QApplication) -> None:
        self.app = qt_app
        self.config = load_config()
        self.recorder = ScreenRecorder()
        self.dictator = RealtimeDictator(
            model_size=self.config.stt_model,
            clean_audio=self.config.voice_clean_enabled,
            voiceprint_enabled=self.config.voiceprint_enabled,
            voiceprint_threshold=self.config.voiceprint_threshold,
        )
        self.wake_listener = WakeWordListener(
            wake_phrase=self.config.wake_phrase,
            kws_threshold=self.config.wake_threshold,
            voiceprint=self.dictator.voiceprint,
            cleaner=self.dictator.cleaner,
            voiceprint_enabled=self.config.voiceprint_enabled,
            voiceprint_threshold=self.config.voiceprint_threshold,
            clean_audio=self.config.voice_clean_enabled,
        )
        self._snip_overlay: SnipOverlay | None = None
        self._available_models: list[tuple[str, str]] = list(FALLBACK_MODELS)
        self._available_adapters = detect_available_adapters(self.config)

        self.brain = self._init_brain(self.config)
        self.adapter: BaseAgentAdapter = create_adapter(self.config.active_adapter, self.config)
        if self.config.active_adapter != self.adapter.adapter_id:
            self.config.active_adapter = self.adapter.adapter_id
            save_config(self.config)

        self.spotlight = SpotlightWidget(
            current_adapter=self.adapter.adapter_id,
            adapters=self._available_adapters,
            current_model=self.config.model,
        )
        self.orb = FloatingOrb()
        self.rec_badge = RecordingBadge()

        # Wire orb & recording badge
        self.orb.clicked.connect(self.toggle_spotlight)
        self.rec_badge.stop_clicked.connect(self.toggle_recording)

        # Wire Spotlight actions
        self.spotlight.send_requested.connect(self._on_send_requested)
        self.spotlight.snip_requested.connect(self.start_snip)
        self.spotlight.fullscreen_requested.connect(self.take_fullscreen_shot)
        self.spotlight.window_capture_requested.connect(self.capture_specific_window)
        self.spotlight.record_requested.connect(self.toggle_recording)
        self.spotlight.dictate_requested.connect(self.toggle_dictation)
        self.spotlight.new_session_requested.connect(self._on_new_session)
        self.spotlight.resume_chat_requested.connect(self._on_resume_chat)
        self.spotlight.settings_requested.connect(self.open_settings)
        self.spotlight.voice_enroll_requested.connect(self.open_voice_enrollment)
        self.spotlight.toggle_wake_requested.connect(self.toggle_wake_word)
        self.spotlight.toggle_orb_requested.connect(self.toggle_orb)
        self.spotlight.set_wake_state(self.config.wake_word_enabled, self.config.wake_phrase)
        self.spotlight.adapter_selected.connect(self._on_adapter_selected)
        self.spotlight.model_selected.connect(self._on_model_selected)
        self.spotlight.quit_requested.connect(self.quit)

        self._connect_adapter_signals(self.adapter)
        self.adapter.refresh_models_async()

        # Wire real-time local voice dictation
        self.dictator.state_changed.connect(self._on_dictation_state_changed)
        self.dictator.transcript_updated.connect(self.spotlight.set_dictated_text)
        self.dictator.final_ready.connect(self.spotlight.set_dictated_text)
        self.dictator.error_occurred.connect(self._on_agent_error)

        # Wire always-on "Hey TARA!" wake-word listener
        self.wake_listener.wake_detected.connect(self._on_wake_detected)
        self.wake_listener.state_changed.connect(self._on_wake_state_changed)

        # Pre-warm Whisper + GTCRN denoiser + speaker verifier in background for 0ms mic start
        if self.config.prewarm_stt:
            QTimer.singleShot(3000, self.dictator.prewarm_async)
        if self.config.wake_word_enabled:
            QTimer.singleShot(1500, self.wake_listener.start)

        # Sync external transcripts & populate Recent Chats in background so startup is instant
        self._sync_brain_async()

        # System tray icon
        self.tray = QSystemTrayIcon(_build_tray_icon(), self.app)
        self.tray.setToolTip("Project TARA (Ctrl+Shift+Space)")
        menu = QMenu()

        act_open = QAction("Summon TARA (Ctrl+Shift+Space)", menu)
        act_open.triggered.connect(self.toggle_spotlight)
        menu.addAction(act_open)

        act_snip = QAction("Snip Screenshot (Ctrl+Shift+S)", menu)
        act_snip.triggered.connect(self.start_snip)
        menu.addAction(act_snip)

        act_rec = QAction("Start / Stop Recording (Ctrl+Shift+R)", menu)
        act_rec.triggered.connect(self.toggle_recording)
        menu.addAction(act_rec)

        act_dict = QAction("Start / Stop Voice Dictation (Ctrl+Shift+D)", menu)
        act_dict.triggered.connect(self.toggle_dictation)
        menu.addAction(act_dict)

        menu.addSeparator()

        act_orb = QAction("Show / Hide Floating Orb", menu)
        act_orb.triggered.connect(self.toggle_orb)
        menu.addAction(act_orb)

        act_voice = QAction("Voiceprint Enrollment…", menu)
        act_voice.triggered.connect(self.open_voice_enrollment)
        menu.addAction(act_voice)

        self.act_wake_toggle = QAction(self._wake_menu_label(), menu)
        self.act_wake_toggle.triggered.connect(self.toggle_wake_word)
        menu.addAction(self.act_wake_toggle)

        act_settings = QAction("Settings…", menu)
        act_settings.triggered.connect(self.open_settings)
        menu.addAction(act_settings)

        act_quit = QAction("Quit TARA", menu)
        act_quit.triggered.connect(self.quit)
        menu.addAction(act_quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

        # Global Windows hotkeys
        self.hotkeys = GlobalHotkeyManager()
        self.app.installNativeEventFilter(self.hotkeys)
        self.hotkeys.register_defaults(
            on_toggle_drawer=self.toggle_spotlight,
            on_snip=self.start_snip,
            on_toggle_record=self.toggle_recording,
            on_toggle_dictate=self.toggle_dictation,
        )

        if self.config.show_floating_orb:
            self.orb.show()

    def _connect_adapter_signals(self, adapter: BaseAgentAdapter) -> None:
        adapter.status_changed.connect(self._on_status_changed)
        adapter.models_loaded.connect(self._on_models_loaded)
        adapter.token_received.connect(self.spotlight.append_token)
        adapter.tool_event.connect(self.spotlight.on_tool_event)
        adapter.thinking_event.connect(self.spotlight.on_thinking_event)
        adapter.turn_completed.connect(self._on_turn_completed)
        adapter.response_finished.connect(self.spotlight.finish_response)
        adapter.error_occurred.connect(self._on_agent_error)

    def _init_brain(self, cfg: TaraConfig) -> BrainService | None:
        try:
            return BrainService(
                brain_root=Path(cfg.brain_root),
                db_path=Path(cfg.db_path),
                agent_write_subdir=cfg.agent_write_subdir,
                sync_antigravity=cfg.sync_antigravity_transcripts,
                sync_claude=cfg.sync_claude_transcripts,
                sync_codex=cfg.sync_codex_transcripts,
            )
        except Exception:
            return None

    def _sync_brain_async(self) -> None:
        if not self.brain:
            return

        def _worker() -> None:
            try:
                self.brain.sync_sources()
            except Exception:
                pass

        t = threading.Thread(target=_worker, name="TaraBrainSync", daemon=True)
        t.start()
        self._refresh_recent_chats()
        QTimer.singleShot(2500, self._refresh_recent_chats)

    def _refresh_recent_chats(self) -> None:
        if not self.brain:
            return
        try:
            recent = self.brain.list_recent_chats(source="all", limit=18)
            self.spotlight.set_recent_chats(recent)
        except Exception:
            pass

    def _on_send_requested(self, prompt: str, attachments: list) -> None:
        context_block = ""
        if self.brain:
            try:
                context_block = self.brain.build_core_context(prompt)
            except Exception:
                context_block = ""
        if not context_block.strip():
            context_block = build_fallback_persona_context(
                Path(self.config.brain_root) if self.config.brain_root else None,
                self.config.agent_write_subdir,
            )
        self.adapter.send_message(prompt, attachments, context_block=context_block)

    def _on_adapter_selected(self, adapter_id: str) -> None:
        if adapter_id == self.adapter.adapter_id:
            return
        self.adapter.shutdown()
        self.config.active_adapter = adapter_id
        self.config.model = ""
        save_config(self.config)

        self.adapter = create_adapter(adapter_id, self.config)
        self._connect_adapter_signals(self.adapter)
        self.spotlight.set_current_adapter(self.adapter.adapter_id)
        self.spotlight.set_current_model("")
        self.adapter.refresh_models_async()

    def _on_turn_completed(self, info: dict) -> None:
        cid = info.get("conversation_id") or ""
        if not self.brain or not cid:
            return

        def _log_bg() -> None:
            try:
                prompt = info.get("prompt") or ""
                response = info.get("response") or ""
                tools = info.get("tools") or []
                attachments = info.get("attachments") or []
                model = info.get("model") or ""
                title = prompt.splitlines()[0][:64] if prompt else "TARA Chat"

                if prompt or attachments:
                    self.brain.log_chat_turn(
                        conversation_id=cid,
                        role="user",
                        content=prompt or "(Attached capture)",
                        title=title,
                        model=model,
                        attachments=attachments,
                        source="tara-shell",
                    )
                if response:
                    self.brain.log_chat_turn(
                        conversation_id=cid,
                        role="assistant",
                        content=response,
                        title=title,
                        model=model,
                        tools=tools,
                        source="tara-shell",
                    )
            except Exception:
                pass

        threading.Thread(target=_log_bg, name="TaraChatLog", daemon=True).start()
        QTimer.singleShot(300, self._refresh_recent_chats)

    def _on_new_session(self) -> None:
        self.adapter.new_session()
        self.config.last_conversation_id = ""
        save_config(self.config)

    def _on_resume_chat(self, conversation_id: str) -> None:
        # Auto-switch engine if resuming a Claude / Codex / Ollama conversation
        target_adapter = self.adapter.adapter_id
        if conversation_id.startswith("claude_"):
            target_adapter = "claude"
        elif conversation_id.startswith("codex_"):
            target_adapter = "codex"
        elif conversation_id.startswith("ollama_"):
            target_adapter = "ollama"
        if target_adapter != self.adapter.adapter_id:
            avail_ids = [a[0] for a in self._available_adapters]
            if target_adapter in avail_ids:
                self._on_adapter_selected(target_adapter)

        self.adapter.resume_session(conversation_id)
        self.config.last_conversation_id = conversation_id
        save_config(self.config)

        if self.brain:
            try:
                data = self.brain.get_chat(conversation_id, max_turns=40)
                if data.get("found") and data.get("turns"):
                    self.spotlight.load_conversation_thread(
                        title=data.get("title") or conversation_id[:12],
                        source=data.get("source") or "tara-shell",
                        turns=data["turns"],
                    )
            except Exception:
                pass

    def _on_models_loaded(self, models: list) -> None:
        self._available_models = models
        self.spotlight.set_available_models(models)

    def _on_model_selected(self, model_id: str) -> None:
        self.config.model = model_id
        save_config(self.config)
        self.adapter.set_model(model_id)

    def _on_status_changed(self, state: str, message: str) -> None:
        self.orb.set_busy(state == "busy")
        self.spotlight.set_status(state, message)

    def _on_agent_error(self, message: str) -> None:
        self.spotlight.summon()
        self.spotlight.show_error(message)

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.Trigger:
            self.toggle_spotlight()

    def toggle_spotlight(self) -> None:
        if self.spotlight.isVisible():
            self.spotlight.hide()
        else:
            self.spotlight.summon()

    def toggle_orb(self) -> None:
        self.config.show_floating_orb = not self.config.show_floating_orb
        save_config(self.config)
        if self.config.show_floating_orb:
            self.orb.show()
            self.orb.raise_()
        else:
            self.orb.hide()

    def start_snip(self) -> None:
        self._was_orb_visible = self.orb.isVisible()
        self.spotlight.hide()
        self.orb.hide()
        QTimer.singleShot(130, self._launch_snip_overlay)

    def _launch_snip_overlay(self) -> None:
        self._snip_overlay = SnipOverlay()
        self._snip_overlay.captured.connect(self._on_capture_ready)
        self._snip_overlay.cancelled.connect(self._on_snip_cancelled)
        self._snip_overlay.show_snip()

    def _on_snip_cancelled(self) -> None:
        if getattr(self, "_was_orb_visible", self.config.show_floating_orb):
            self.orb.show()

    def take_fullscreen_shot(self) -> None:
        # TARA is already invisible to capture via WDA_EXCLUDEFROMCAPTURE, so grab immediately!
        try:
            path = capture_fullscreen()
            self._on_capture_ready(str(path))
        except Exception as exc:
            self.spotlight.summon()
            self.spotlight.show_error(f"Screenshot failed: {exc}")

    def capture_specific_window(self, hwnd: int) -> None:
        try:
            path = capture_window_hwnd(hwnd)
            self._on_capture_ready(str(path))
        except Exception as exc:
            self.spotlight.summon()
            self.spotlight.show_error(f"Window capture failed: {exc}")

    def _on_capture_ready(self, file_path: str) -> None:
        if self.config.show_floating_orb:
            self.orb.show()
        self.spotlight.add_attachment(file_path)
        self.spotlight.summon()

    def toggle_recording(self) -> None:
        if not self.recorder.is_recording:
            try:
                audio_dev = self.config.audio_device if self.config.record_audio else ""
                self.recorder.start(fps=self.config.recording_fps, audio_device=audio_dev)
                self.spotlight.set_recording(True)
                self.spotlight.hide()
                self.rec_badge.start_badge()
            except Exception as exc:
                self.spotlight.summon()
                self.spotlight.show_error(f"Could not start recording: {exc}")
        else:
            self.rec_badge.stop_badge()
            self.spotlight.set_recording(False)
            out_path = self.recorder.stop()
            if out_path:
                self._on_capture_ready(str(out_path))
            else:
                self.spotlight.summon()
                detail = f"\n{self.recorder.last_error}" if self.recorder.last_error else ""
                self.spotlight.show_error(f"Recording stopped, but no video file was saved.{detail}")

    def _wake_menu_label(self) -> str:
        state = "On" if self.config.wake_word_enabled else "Off"
        return f'Wake Word ("{self.config.wake_phrase}"): {state}'

    def _on_wake_state_changed(self, state: str, label: str) -> None:
        if state == "listening":
            self.tray.setToolTip(f'Project TARA — {label} (Ctrl+Shift+Space)')
        else:
            self.tray.setToolTip("Project TARA (Ctrl+Shift+Space)")

    def _on_wake_detected(self, phrase: str, score: float) -> None:
        self.wake_listener.pause()
        self.spotlight.summon()
        self.spotlight.status_badge.setText(f'✦ Woken by "{phrase}"')
        if self.config.wake_auto_dictate and not self.dictator.is_listening:
            QTimer.singleShot(140, self._start_dictation_after_wake)

    def _start_dictation_after_wake(self) -> None:
        if not self.dictator.is_listening:
            existing = self.spotlight.input_edit.toPlainText()
            self.dictator.start(existing_text=existing)

    def _on_dictation_state_changed(self, state: str, label: str) -> None:
        self.spotlight.set_dictation_state(state, label)
        if state in ("idle", "error") and self.config.wake_word_enabled:
            QTimer.singleShot(250, self.wake_listener.resume)

    def toggle_wake_word(self) -> None:
        self.config.wake_word_enabled = not self.config.wake_word_enabled
        save_config(self.config)
        self.wake_listener.configure(
            enabled=self.config.wake_word_enabled,
            wake_phrase=self.config.wake_phrase,
            kws_threshold=self.config.wake_threshold,
            voiceprint_enabled=self.config.voiceprint_enabled,
            voiceprint_threshold=self.config.voiceprint_threshold,
            clean_audio=self.config.voice_clean_enabled,
        )
        self.spotlight.set_wake_state(self.config.wake_word_enabled, self.config.wake_phrase)
        if hasattr(self, "act_wake_toggle"):
            self.act_wake_toggle.setText(self._wake_menu_label())

    def toggle_dictation(self) -> None:
        if not self.dictator.is_listening:
            self.wake_listener.pause()
            self.spotlight.summon()
            existing = self.spotlight.input_edit.toPlainText()
            self.dictator.start(existing_text=existing)
        else:
            self.dictator.stop()

    def open_voice_enrollment(self) -> None:
        if self.dictator.is_listening:
            self.dictator.stop()
        self.wake_listener.pause()
        try:
            dlg = VoiceEnrollDialog(
                voiceprint=self.dictator.voiceprint,
                cleaner=self.dictator.cleaner,
                threshold=self.config.voiceprint_threshold,
                parent=self.spotlight if self.spotlight.isVisible() else None,
            )
            dlg.exec()
        finally:
            if self.config.wake_word_enabled:
                QTimer.singleShot(200, self.wake_listener.resume)

    def open_persona_file(self) -> None:
        try:
            import os

            if self.brain:
                pf = self.brain.md.ensure_persona_file()
            else:
                from markdown_sync import MarkdownSync

                pf = MarkdownSync(
                    Path(self.config.brain_root), self.config.agent_write_subdir
                ).ensure_persona_file()
            os.startfile(str(pf))
        except Exception as exc:
            self.spotlight.show_error(f"Could not open Persona.md: {exc}")

    def open_settings(self) -> None:
        self._available_adapters = detect_available_adapters(self.config)
        self.wake_listener.pause()
        dlg = SettingsDialog(
            self.config,
            adapters=self._available_adapters,
            models=self._available_models,
            voiceprint=self.dictator.voiceprint,
            cleaner=self.dictator.cleaner,
            parent=self.spotlight if self.spotlight.isVisible() else None,
        )
        dlg.login_requested.connect(self.adapter.launch_login)
        dlg.edit_persona_requested.connect(self.open_persona_file)
        saved = bool(dlg.exec())
        if saved:
            new_cfg = dlg.build_config()
            adapter_changed = new_cfg.active_adapter != self.adapter.adapter_id
            stt_changed = new_cfg.stt_model != self.config.stt_model
            self.config = new_cfg
            save_config(self.config)
            if adapter_changed:
                self._on_adapter_selected(self.config.active_adapter)
            else:
                self.adapter.reconfigure(self.config)
            self.brain = self._init_brain(self.config)
            self._sync_brain_async()
            self.dictator.configure(
                model_size=self.config.stt_model,
                clean_audio=self.config.voice_clean_enabled,
                voiceprint_enabled=self.config.voiceprint_enabled,
                voiceprint_threshold=self.config.voiceprint_threshold,
            )
            if self.config.prewarm_stt and stt_changed:
                self.dictator.prewarm_async()
            self.wake_listener.configure(
                enabled=self.config.wake_word_enabled,
                wake_phrase=self.config.wake_phrase,
                kws_threshold=self.config.wake_threshold,
                voiceprint_enabled=self.config.voiceprint_enabled,
                voiceprint_threshold=self.config.voiceprint_threshold,
                clean_audio=self.config.voice_clean_enabled,
            )
            self.spotlight.set_wake_state(self.config.wake_word_enabled, self.config.wake_phrase)
            if hasattr(self, "act_wake_toggle"):
                self.act_wake_toggle.setText(self._wake_menu_label())
            self.spotlight.set_current_model(self.config.model)
            if self.config.show_floating_orb:
                self.orb.show()
            else:
                self.orb.hide()
        if self.config.wake_word_enabled:
            QTimer.singleShot(200, self.wake_listener.resume)

    def quit(self) -> None:
        self.wake_listener.stop()
        if self.dictator.is_listening:
            self.dictator.stop()
        if self.recorder.is_recording:
            self.recorder.stop()
        self.rec_badge.stop_badge()
        self.hotkeys.unregister_all()
        self.adapter.shutdown()
        self.tray.hide()
        self.app.quit()


def _acquire_single_instance_mutex():
    ERROR_ALREADY_EXISTS = 183
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, "Local\\ProjectTARA_SingleInstance")
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        if handle:
            kernel32.CloseHandle(handle)
        return None
    return handle


def main() -> int:
    mutex = _acquire_single_instance_mutex()
    if mutex is None:
        return 0

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Project TARA")

    controller = TaraApp(app)
    app.aboutToQuit.connect(controller.hotkeys.unregister_all)
    rc = app.exec()
    ctypes.windll.kernel32.CloseHandle(mutex)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
