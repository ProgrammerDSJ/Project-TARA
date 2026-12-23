"""Claude Code CLI (`claude`) adapter for Project TARA."""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QObject

from adapters.base import BaseAgentAdapter
from config import CAPTURES_DIR, TaraConfig, find_cli_binary

CLAUDE_MODELS: list[tuple[str, str]] = [
    ("", "Claude Default"),
    ("sonnet", "Claude Sonnet"),
    ("opus", "Claude Opus"),
    ("haiku", "Claude Haiku"),
]


class ClaudeAdapter(BaseAgentAdapter):
    """Runs headless streaming turns via Claude Code (`claude -p --output-format stream-json`)."""

    adapter_id = "claude"
    display_name = "Claude Code"

    def __init__(self, config: TaraConfig, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._session_id: str | None = None
        self._active_proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._check_ready()
        self.refresh_models_async()

    def _check_ready(self) -> None:
        if find_cli_binary("claude"):
            self.status_changed.emit("ready", "TARA · Claude Code")
        else:
            self.status_changed.emit("error", "claude CLI not found")

    def refresh_models_async(self) -> None:
        self.models_loaded.emit(list(CLAUDE_MODELS))

    def reconfigure(self, config: TaraConfig) -> None:
        self._config = config
        self._check_ready()

    def set_model(self, model_id: str) -> None:
        self._config.model = model_id

    def new_session(self) -> None:
        with self._lock:
            self._session_id = None
        self._check_ready()

    def resume_session(self, conversation_id: str) -> None:
        with self._lock:
            raw = conversation_id.removeprefix("claude_")
            self._session_id = raw or None
        self.status_changed.emit("ready", "Resumed Claude chat")

    def cancel_current(self) -> None:
        with self._lock:
            proc = self._active_proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass

    def send_message(
        self,
        prompt: str,
        attachments: Sequence[str] = (),
        context_block: str = "",
    ) -> None:
        threading.Thread(
            target=self._run_turn,
            args=(prompt, list(attachments), context_block),
            name="TaraClaudeTurn",
            daemon=True,
        ).start()

    def _run_turn(self, prompt: str, attachments: list[str], context_block: str) -> None:
        claude_bin = find_cli_binary("claude")
        if not claude_bin:
            self.status_changed.emit("error", "claude CLI not found")
            self.error_occurred.emit("Claude Code CLI (`claude`) was not found on PATH.")
            return

        valid_files = [str(Path(p).resolve()) for p in attachments if Path(p).exists()]
        text = prompt.strip()
        if valid_files:
            files_block = "\n".join(f"- {fp}" for fp in valid_files)
            text = (
                f"Attached file(s) — inspect directly:\n{files_block}\n\n"
                f"User request: {text or 'Inspect and explain concisely.'}"
            )
        if not text:
            return

        self.status_changed.emit("busy", "Thinking…")

        cmd = [
            claude_bin,
            "-p",
            text,
            "--output-format",
            "stream-json",
            "--verbose",
            "--add-dir",
            str(CAPTURES_DIR),
            "--allowedTools",
            "mcp__tara-brain__*,mcp__tara-screen__*,mcp__tara-router__*",
        ]
        if self._config.brain_root and Path(self._config.brain_root).exists():
            cmd += ["--add-dir", self._config.brain_root]
        if context_block:
            cmd += ["--append-system-prompt", context_block]

        if self._config.agent_mode == "auto":
            cmd += ["--dangerously-skip-permissions"]
        elif self._config.agent_mode == "plan":
            cmd += ["--permission-mode", "plan"]
        else:
            cmd += ["--permission-mode", "acceptEdits"]

        model = self._config.model.strip()
        if model and not model.startswith(("gemini-", "o3", "o4", "gpt-", "granite")):
            cmd += ["--model", model]
        if self._session_id:
            cmd += ["--resume", self._session_id]

        cwd = (
            self._config.workspace_dir
            if self._config.workspace_dir and Path(self._config.workspace_dir).exists()
            else str(CAPTURES_DIR)
        )

        collected: list[str] = []
        final_result: str | None = None
        tools_used: list[str] = []
        step_counter = 0

        try:
            proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            with self._lock:
                self._active_proc = proc

            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line or not line.startswith("{"):
                    continue
                try:
                    evt = json.loads(line)
                except json.JSONDecodeError:
                    continue

                sid = evt.get("session_id")
                if sid:
                    self._session_id = sid

                etype = evt.get("type")
                if etype == "assistant":
                    msg = evt.get("message") or {}
                    content = msg.get("content") or []
                    if isinstance(content, list):
                        for block in content:
                            if not isinstance(block, dict):
                                continue
                            btype = block.get("type")
                            if btype == "text" and block.get("text"):
                                chunk = str(block["text"])
                                collected.append(chunk)
                                self.token_received.emit(chunk)
                            elif btype == "tool_use":
                                step_counter += 1
                                tname = str(block.get("name") or "tool")
                                inp = block.get("input") or {}
                                summary = str(next(iter(inp.values())))[:60] if isinstance(inp, dict) and inp else ""
                                if tname not in tools_used:
                                    tools_used.append(tname)
                                self.tool_event.emit(
                                    {
                                        "step_index": step_counter,
                                        "state": "DONE",
                                        "tool_name": tname,
                                        "summary": summary,
                                        "duration": 0.0,
                                    }
                                )
                elif etype == "result":
                    if evt.get("is_error"):
                        err = str(evt.get("result") or "Claude Code returned an error.")
                        self.status_changed.emit("error", "Error")
                        self.error_occurred.emit(err)
                        return
                    if evt.get("result"):
                        final_result = str(evt["result"])

            stderr_out = proc.stderr.read().strip() if proc.stderr else ""
            rc = proc.wait()
            if rc != 0 and not collected and not final_result:
                self.status_changed.emit("error", "Error")
                self.error_occurred.emit(stderr_out or f"Claude Code exited with code {rc}.")
                return

            output = (final_result if final_result is not None else "\n".join(collected)).strip()
            conv_id = f"claude_{self._session_id}" if self._session_id else "claude_session"
            self.turn_completed.emit(
                {
                    "conversation_id": conv_id,
                    "prompt": prompt.strip(),
                    "response": output,
                    "tools": tools_used,
                    "attachments": attachments,
                    "model": self._config.model,
                    "source": "tara-shell",
                }
            )
            self.response_finished.emit(output)
            self.status_changed.emit("ready", "TARA · Claude Code")
        except Exception as exc:
            self.status_changed.emit("error", "Error")
            self.error_occurred.emit(f"Claude Code error:\n{exc}")
        finally:
            with self._lock:
                self._active_proc = None
