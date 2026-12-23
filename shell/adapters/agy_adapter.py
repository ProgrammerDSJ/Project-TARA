"""Warm persistent Antigravity CLI (`agy`) adapter for Project TARA."""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QObject

from adapters.base import BaseAgentAdapter
from config import CAPTURES_DIR, TaraConfig

FALLBACK_MODELS: list[tuple[str, str]] = [
    ("", "Default (Auto)"),
    ("gemini-4-neon-low", "Gemini 4 Neon (Low)"),
    ("gemini-4-neon-medium", "Gemini 4 Neon (Medium)"),
    ("gemini-4-neon-high", "Gemini 4 Neon (High)"),
    ("gemini-4-carbon-low", "Gemini 4 Carbon (Low)"),
    ("gemini-4-carbon-medium", "Gemini 4 Carbon (Medium)"),
    ("gemini-4-hydrogen-low", "Gemini 4 Hydrogen (Low)"),
    ("claude-sonnet-5-5-low", "Claude Sonnet 5.5 (Low)"),
    ("claude-sonnet-5-5-medium", "Claude Sonnet 5.5 (Medium)"),
    ("claude-opus-5-5-medium", "Claude Opus 5.5 (Medium)"),
]


def fetch_available_models(agy_path: str | None) -> list[tuple[str, str]]:
    if not agy_path:
        return list(FALLBACK_MODELS)
    try:
        proc = subprocess.run(
            [agy_path, "models"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=12,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        models: list[tuple[str, str]] = [("", "Default (Auto)")]
        for line in proc.stdout.splitlines():
            line = line.strip()
            if "\t" in line:
                mid, label = line.split("\t", 1)
                mid, label = mid.strip(), label.strip()
                if mid and label:
                    models.append((mid, label))
        return models if len(models) > 1 else list(FALLBACK_MODELS)
    except Exception:
        return list(FALLBACK_MODELS)


def _summarize_tool_call(tool_name: str, tool_info: dict) -> tuple[str, str]:
    params = tool_info.get("parameters") or {}
    if not isinstance(params, dict):
        params = {}

    if tool_name == "call_mcp_tool":
        srv = params.get("ServerName") or params.get("server_name") or "mcp"
        tname = params.get("ToolName") or params.get("tool_name") or "tool"
        args = params.get("Arguments") or {}
        display = f"{srv}.{tname}"
        summary = str(next(iter(args.values()))) if isinstance(args, dict) and args else ""
    else:
        display = tool_name
        summary = ""
        for key in ("Path", "path", "CommandLine", "command", "query", "Query", "url", "TargetFile", "module_name"):
            if key in params and params[key]:
                val = str(params[key])
                if key in ("Path", "path", "TargetFile"):
                    val = Path(val).name or val
                summary = val
                break
        if not summary and params:
            summary = str(next(iter(params.values())))

    summary = summary.replace("\n", " ").strip()
    if len(summary) > 64:
        summary = summary[:61] + "…"
    return display, summary


class AgyAdapter(BaseAgentAdapter):
    """Keeps a warm persistent `agy --input-format stream-json --output-format stream-json` process."""

    adapter_id = "agy"
    display_name = "Antigravity"

    def __init__(self, config: TaraConfig, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = config
        # Always start clean on fresh app launch (never silently hijack an old conversation!)
        self._conversation_id: str | None = None
        self._resume_id: str | None = None
        self._injected_cids: set[str] = set()
        self._needs_persona_injection: bool = True

        self._proc: subprocess.Popen | None = None
        self._proc_lock = threading.Lock()
        self._turn_lock = threading.Lock()

        self._check_ready()
        self.refresh_models_async()
        self._warm_shared_server_async()

    def _check_ready(self) -> None:
        if self._config.resolved_agy_path():
            self.status_changed.emit("ready", "TARA · Antigravity")
        else:
            self.status_changed.emit("error", "agy CLI not found")

    def _warm_shared_server_async(self) -> None:
        """Start agy's shared background CLI server once so sessions boot in milliseconds."""
        agy = self._config.resolved_agy_path()
        if not agy:
            return

        def _worker() -> None:
            try:
                subprocess.run(
                    [agy, "server", "start"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=15,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            except Exception:
                pass

        threading.Thread(target=_worker, name="TaraAgyServerWarm", daemon=True).start()

    def refresh_models_async(self) -> None:
        def _worker() -> None:
            self.models_loaded.emit(fetch_available_models(self._config.resolved_agy_path()))

        threading.Thread(target=_worker, name="TaraAgyModels", daemon=True).start()

    def _stop_persistent_proc(self) -> None:
        with self._proc_lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin:
                    proc.stdin.close()
                proc.terminate()
            except Exception:
                pass

    def reconfigure(self, config: TaraConfig) -> None:
        self._config = config
        if self._conversation_id:
            self._resume_id = self._conversation_id
        if not self._resume_id or self._resume_id not in self._injected_cids:
            self._needs_persona_injection = True
        self._stop_persistent_proc()
        self._check_ready()

    def set_model(self, model_id: str) -> None:
        if model_id != self._config.model:
            self._config.model = model_id
            # Preserve active conversation when switching models mid-session
            if self._conversation_id:
                self._resume_id = self._conversation_id
            if not self._resume_id or self._resume_id not in self._injected_cids:
                self._needs_persona_injection = True
            self._stop_persistent_proc()

    def new_session(self) -> None:
        """Explicitly start a brand-new, completely isolated Antigravity conversation."""
        self._stop_persistent_proc()
        self._conversation_id = None
        self._resume_id = None
        self._needs_persona_injection = True
        self._check_ready()

    def resume_session(self, conversation_id: str) -> None:
        self._stop_persistent_proc()
        if not conversation_id.startswith(("claude_", "codex_", "ollama_")):
            self._conversation_id = conversation_id
            self._resume_id = conversation_id
            # Inject TARA persona if this session hasn't received it yet (e.g. IDE chat or fresh boot)
            self._needs_persona_injection = conversation_id not in self._injected_cids
        else:
            self._needs_persona_injection = True
        self.status_changed.emit("ready", "Resumed chat")

    def cancel_current(self) -> None:
        self._stop_persistent_proc()

    def shutdown(self) -> None:
        self._stop_persistent_proc()

    def launch_login(self) -> None:
        agy = self._config.resolved_agy_path()
        if not agy:
            self.error_occurred.emit("Antigravity CLI (agy) was not found.")
            return
        try:
            subprocess.Popen(["cmd.exe", "/k", agy, "login"], creationflags=subprocess.CREATE_NEW_CONSOLE)
        except Exception as exc:
            self.error_occurred.emit(f"Could not launch login: {exc}")

    def send_message(
        self,
        prompt: str,
        attachments: Sequence[str] = (),
        context_block: str = "",
    ) -> None:
        threading.Thread(
            target=self._run_turn,
            args=(prompt, list(attachments), context_block),
            name="TaraAgyTurn",
            daemon=True,
        ).start()

    def _should_inject_persona(self, context_block: str) -> bool:
        if not context_block:
            return False
        if self._needs_persona_injection:
            return True
        if not self._conversation_id or self._conversation_id not in self._injected_cids:
            return True
        return False

    def _build_prompt(
        self, prompt: str, attachments: list[str], context_block: str, *, inject_persona: bool
    ) -> str:
        text = prompt.strip()
        valid_files = [str(Path(p).resolve()) for p in attachments if Path(p).exists()]
        parts: list[str] = []

        # Inject TARA core persona + Rules whenever starting/joining an un-injected session
        if inject_persona and context_block:
            parts.append(context_block)

        if valid_files:
            files_block = "\n".join(f"- {fp}" for fp in valid_files)
            user_ask = text or "Inspect this capture, explain what's on screen, and help me concisely."
            parts.append(
                f"Attached file(s) — inspect with read_file/view_file:\n{files_block}\n\nUser request: {user_ask}"
            )
        elif text:
            parts.append(text)

        return "\n\n".join(parts).strip()

    def _ensure_warm_process(self) -> subprocess.Popen:
        with self._proc_lock:
            if self._proc is not None and self._proc.poll() is None:
                return self._proc

            agy = self._config.resolved_agy_path()
            if not agy:
                raise RuntimeError("Antigravity CLI (agy) was not found.")

            cmd = [
                agy,
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--print=",
                "--effort",
                self._config.reasoning_effort or "low",
                "--add-dir",
                str(CAPTURES_DIR),
            ]
            if self._config.brain_root and Path(self._config.brain_root).exists():
                cmd += ["--add-dir", self._config.brain_root]

            if self._config.agent_mode == "auto":
                cmd += ["--mode", "auto", "--dangerously-skip-permissions"]
            elif self._config.agent_mode in ("accept-edits", "plan"):
                cmd += ["--mode", self._config.agent_mode]

            if self._config.model.strip():
                cmd += ["--model", self._config.model.strip()]
            if self._resume_id:
                cmd += ["--resume", self._resume_id]

            cwd = (
                self._config.workspace_dir
                if self._config.workspace_dir and Path(self._config.workspace_dir).exists()
                else str(CAPTURES_DIR)
            )

            self._proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            return self._proc

    def _run_turn(self, prompt: str, attachments: list[str], context_block: str) -> None:
        with self._turn_lock:
            inject_persona = self._should_inject_persona(context_block)
            full_prompt = self._build_prompt(
                prompt, attachments, context_block, inject_persona=inject_persona
            )
            if not full_prompt:
                return
            self.status_changed.emit("busy", "Thinking…")
            collected: list[str] = []
            final_response: str | None = None
            tools_used: list[str] = []

            try:
                proc = self._ensure_warm_process()
                assert proc.stdin is not None and proc.stdout is not None

                # Send one NDJSON user turn over the warm persistent pipe
                payload = {"event": "user", "message": {"content": full_prompt}}
                proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                proc.stdin.flush()

                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if not line or not line.startswith("{"):
                        continue
                    try:
                        evt = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    etype = evt.get("event")
                    if etype == "init":
                        cid = evt.get("conversation_id")
                        if cid:
                            self._conversation_id = cid
                            self._resume_id = cid
                    elif etype == "step_update":
                        su = evt.get("step_update") or {}
                        cid = su.get("conversation_id")
                        if cid:
                            self._conversation_id = cid
                            self._resume_id = cid

                        stype = su.get("step_type", "")
                        state = su.get("state", "")
                        step_idx = int(su.get("step_index", 0))
                        delta = su.get("text_delta", "")

                        if stype == "agent_response":
                            if delta:
                                collected.append(delta)
                                self.token_received.emit(delta)
                            elif state == "DONE":
                                usage = su.get("usage") or {}
                                t_tokens = int(usage.get("thinking_tokens", 0) or 0)
                                dur = float(su.get("duration_seconds", 0.0) or 0.0)
                                if t_tokens > 0:
                                    self.thinking_event.emit(t_tokens, dur)
                        elif stype == "tool" or su.get("tool_name"):
                            raw_name = su.get("tool_name") or (su.get("tool_info") or {}).get("name") or "tool"
                            tool_info = su.get("tool_info") or {}
                            display_name, summary = _summarize_tool_call(raw_name, tool_info)
                            if display_name not in tools_used:
                                tools_used.append(display_name)
                            dur = float(su.get("duration_seconds", 0.0) or 0.0)
                            self.tool_event.emit(
                                {
                                    "step_index": step_idx,
                                    "state": state or "ACTIVE",
                                    "tool_name": display_name,
                                    "summary": summary,
                                    "duration": dur,
                                }
                            )
                    elif etype == "result":
                        res = evt.get("result") or {}
                        cid = res.get("conversation_id")
                        if cid:
                            self._conversation_id = cid
                            self._resume_id = cid
                        if res.get("status") == "SUCCESS":
                            final_response = res.get("response")
                        else:
                            err_msg = res.get("error") or res.get("response") or "Request failed."
                            self.status_changed.emit("error", "Error")
                            self.error_occurred.emit(str(err_msg))
                            return
                        # Turn complete — leave `proc` warm and alive for next turn!
                        break

                if inject_persona and self._conversation_id:
                    self._injected_cids.add(self._conversation_id)
                    self._needs_persona_injection = False
                elif self._conversation_id and self._conversation_id not in self._injected_cids:
                    # Server allocated an unexpected fresh conversation ID; inject persona on next turn
                    self._needs_persona_injection = True
                output = (final_response if final_response is not None else "".join(collected)).strip()
                if not output:
                    stderr_hint = ""
                    if proc.poll() is not None and proc.stderr:
                        stderr_hint = proc.stderr.read().strip()
                        self._stop_persistent_proc()
                    output = (
                        stderr_hint
                        or "*(No text returned by the agent. Check Agent Mode in Settings.)*"
                    )

                self.turn_completed.emit(
                    {
                        "conversation_id": self._conversation_id or "",
                        "prompt": prompt.strip(),
                        "response": output,
                        "tools": tools_used,
                        "attachments": attachments,
                        "model": self._config.model,
                        "source": "tara-shell",
                    }
                )
                self.response_finished.emit(output)
                self.status_changed.emit("ready", "TARA · Antigravity")
            except Exception as exc:
                self._stop_persistent_proc()
                self.status_changed.emit("error", "Error")
                self.error_occurred.emit(f"TARA connection error:\n{exc}")
