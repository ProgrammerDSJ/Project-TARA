"""OpenAI Codex CLI (`codex`) adapter for Project TARA."""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QObject

from adapters.base import BaseAgentAdapter
from config import CAPTURES_DIR, TaraConfig, find_cli_binary

CODEX_MODELS: list[tuple[str, str]] = [
    ("", "Codex Default"),
    ("gpt-5-codex", "GPT-5 Codex"),
    ("o3", "o3"),
    ("o4-mini", "o4-mini"),
]


class CodexAdapter(BaseAgentAdapter):
    """Runs headless streaming turns via OpenAI Codex (`codex exec --json`)."""

    adapter_id = "codex"
    display_name = "Codex"

    def __init__(self, config: TaraConfig, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._thread_id: str | None = None
        self._active_proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._check_ready()
        self.refresh_models_async()

    def _check_ready(self) -> None:
        if find_cli_binary("codex"):
            self.status_changed.emit("ready", "TARA · Codex")
        else:
            self.status_changed.emit("error", "codex CLI not found")

    def refresh_models_async(self) -> None:
        self.models_loaded.emit(list(CODEX_MODELS))

    def reconfigure(self, config: TaraConfig) -> None:
        self._config = config
        self._check_ready()

    def set_model(self, model_id: str) -> None:
        self._config.model = model_id

    def new_session(self) -> None:
        with self._lock:
            self._thread_id = None
        self._check_ready()

    def resume_session(self, conversation_id: str) -> None:
        with self._lock:
            raw = conversation_id.removeprefix("codex_")
            self._thread_id = raw or None
        self.status_changed.emit("ready", "Resumed Codex chat")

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
            name="TaraCodexTurn",
            daemon=True,
        ).start()

    def _run_turn(self, prompt: str, attachments: list[str], context_block: str) -> None:
        codex_bin = find_cli_binary("codex")
        if not codex_bin:
            self.status_changed.emit("error", "codex CLI not found")
            self.error_occurred.emit("Codex CLI (`codex`) was not found on PATH.")
            return

        valid_files = [str(Path(p).resolve()) for p in attachments if Path(p).exists()]
        parts: list[str] = []
        if context_block and not self._thread_id:
            parts.append(context_block)
        if valid_files:
            files_block = "\n".join(f"- {fp}" for fp in valid_files)
            parts.append(f"Attached file(s):\n{files_block}")
        if prompt.strip():
            parts.append(prompt.strip())
        elif valid_files:
            parts.append("Inspect the attached file(s) and help me concisely.")

        full_prompt = "\n\n".join(parts).strip()
        if not full_prompt:
            return

        self.status_changed.emit("busy", "Thinking…")

        cwd = (
            self._config.workspace_dir
            if self._config.workspace_dir and Path(self._config.workspace_dir).exists()
            else str(CAPTURES_DIR)
        )

        cmd = [codex_bin, "exec", "--json", "--skip-git-repo-check", "-C", cwd]
        if self._config.agent_mode == "auto":
            cmd += ["--dangerously-bypass-approvals-and-sandbox"]
        elif self._config.agent_mode == "plan":
            cmd += ["-s", "read-only"]

        model = self._config.model.strip()
        if model and not model.startswith(("gemini-", "claude-", "sonnet", "opus", "granite")):
            cmd += ["-m", model]

        if self._thread_id:
            cmd += ["resume", self._thread_id, full_prompt]
        else:
            cmd += [full_prompt]

        collected: list[str] = []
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

                etype = evt.get("type", "")
                if etype == "thread.started" and evt.get("thread_id"):
                    self._thread_id = str(evt["thread_id"])
                elif etype in ("item.started", "item.completed"):
                    item = evt.get("item") or {}
                    itype = item.get("type", "")
                    done = etype == "item.completed"
                    if itype == "agent_message" and done and item.get("text"):
                        txt = str(item["text"])
                        collected.append(txt)
                        self.token_received.emit(txt)
                    elif itype in ("command_execution", "mcp_tool_call", "file_change"):
                        step_counter += 1
                        tname = item.get("tool") or itype
                        summary = str(item.get("command") or item.get("server") or "")[:60]
                        if str(tname) not in tools_used:
                            tools_used.append(str(tname))
                        self.tool_event.emit(
                            {
                                "step_index": step_counter,
                                "state": "DONE" if done else "ACTIVE",
                                "tool_name": str(tname),
                                "summary": summary,
                                "duration": 0.0,
                            }
                        )

            stderr_out = proc.stderr.read().strip() if proc.stderr else ""
            rc = proc.wait()
            if rc != 0 and not collected:
                self.status_changed.emit("error", "Error")
                self.error_occurred.emit(stderr_out or f"Codex exited with code {rc}.")
                return

            output = "\n\n".join(collected).strip() or "*(Codex completed with no text output.)*"
            conv_id = f"codex_{self._thread_id}" if self._thread_id else "codex_session"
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
            self.status_changed.emit("ready", "TARA · Codex")
        except Exception as exc:
            self.status_changed.emit("error", "Error")
            self.error_occurred.emit(f"Codex error:\n{exc}")
        finally:
            with self._lock:
                self._active_proc = None
