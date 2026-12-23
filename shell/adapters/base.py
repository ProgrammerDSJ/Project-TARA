"""Pluggable agent adapter interface for Project TARA."""

from __future__ import annotations

from typing import Sequence

from PySide6.QtCore import QObject, Signal


class BaseAgentAdapter(QObject):
    """Unified interface between TARA's UI/Voice shell and any underlying AI agent."""

    status_changed = Signal(str, str)        # ('ready'|'busy'|'error', message)
    models_loaded = Signal(list)             # list[(model_id, display_name)]
    token_received = Signal(str)
    tool_event = Signal(dict)                # {step_index, state, tool_name, summary, duration}
    thinking_event = Signal(int, float)      # (thinking_tokens, duration_seconds)
    turn_completed = Signal(dict)            # {conversation_id, prompt, response, tools, attachments, model, source}
    response_finished = Signal(str)
    error_occurred = Signal(str)

    adapter_id: str = "base"
    display_name: str = "Base"

    def reconfigure(self, config) -> None:
        pass

    def refresh_models_async(self) -> None:
        pass

    def send_message(
        self,
        prompt: str,
        attachments: Sequence[str] = (),
        context_block: str = "",
    ) -> None:
        raise NotImplementedError

    def set_model(self, model_id: str) -> None:
        raise NotImplementedError

    def new_session(self) -> None:
        raise NotImplementedError

    def resume_session(self, conversation_id: str) -> None:
        raise NotImplementedError

    def cancel_current(self) -> None:
        raise NotImplementedError

    def launch_login(self) -> None:
        self.error_occurred.emit(f"Interactive account switch is not used for {self.display_name}.")

    def shutdown(self) -> None:
        self.cancel_current()
