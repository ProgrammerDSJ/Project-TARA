"""Local Offline Ollama adapter for Project TARA (zero internet required)."""

from __future__ import annotations

import base64
import json
import threading
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QObject

from adapters.base import BaseAgentAdapter
from config import TaraConfig


def fetch_ollama_models(base_url: str) -> list[tuple[str, str]]:
    url = f"{base_url.rstrip('/')}/api/tags"
    try:
        with urllib.request.urlopen(url, timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        models: list[tuple[str, str]] = []
        for m in data.get("models") or []:
            name = str(m.get("name") or "")
            if not name or "embed" in name.lower():
                continue
            models.append((name, f"{name} (Local)"))
        return models
    except Exception:
        return []


class OllamaAdapter(BaseAgentAdapter):
    """Streams directly from local Ollama (`/api/chat`) for 100% offline TARA sessions."""

    adapter_id = "ollama"
    display_name = "Ollama (Offline)"

    def __init__(self, config: TaraConfig, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._session_id = f"ollama_{uuid.uuid4().hex[:10]}"
        self._messages: list[dict] = []
        self._cancelled = False
        self._models: list[tuple[str, str]] = []
        self.refresh_models_async()

    def refresh_models_async(self) -> None:
        def _worker() -> None:
            models = fetch_ollama_models(self._config.ollama_url)
            self._models = models
            if models:
                self.models_loaded.emit(models)
                self.status_changed.emit("ready", "TARA · Ollama (Local)")
            else:
                self.models_loaded.emit([("", "No Ollama models running")])
                self.status_changed.emit("error", "Ollama not reachable")

        threading.Thread(target=_worker, name="TaraOllamaModels", daemon=True).start()

    def reconfigure(self, config: TaraConfig) -> None:
        self._config = config
        self.refresh_models_async()

    def set_model(self, model_id: str) -> None:
        self._config.model = model_id

    def new_session(self) -> None:
        self._session_id = f"ollama_{uuid.uuid4().hex[:10]}"
        self._messages.clear()
        self.status_changed.emit("ready", "TARA · Ollama (Local)")

    def resume_session(self, conversation_id: str) -> None:
        self._session_id = conversation_id
        self._messages.clear()
        self.status_changed.emit("ready", "Resumed local chat")

    def cancel_current(self) -> None:
        self._cancelled = True

    def send_message(
        self,
        prompt: str,
        attachments: Sequence[str] = (),
        context_block: str = "",
    ) -> None:
        self._cancelled = False
        threading.Thread(
            target=self._run_turn,
            args=(prompt, list(attachments), context_block),
            name="TaraOllamaTurn",
            daemon=True,
        ).start()

    def _pick_model(self) -> str:
        configured = self._config.model.strip()
        available_ids = [m[0] for m in self._models]
        if configured and configured in available_ids:
            return configured
        if available_ids:
            return available_ids[0]
        return configured

    def _run_turn(self, prompt: str, attachments: list[str], context_block: str) -> None:
        model = self._pick_model()
        if not model:
            self.status_changed.emit("error", "No Ollama model")
            self.error_occurred.emit(
                "No local Ollama chat model found. Make sure `ollama serve` is running "
                "and pull a model (e.g. `ollama pull granite4.2:8b`)."
            )
            return

        images_b64: list[str] = []
        for fp in attachments:
            p = Path(fp)
            if p.exists() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                images_b64.append(base64.b64encode(p.read_bytes()).decode("ascii"))

        user_msg: dict = {"role": "user", "content": prompt.strip() or "Describe this image."}
        if images_b64:
            user_msg["images"] = images_b64

        payload_msgs: list[dict] = []
        if context_block:
            payload_msgs.append({"role": "system", "content": context_block})
        payload_msgs.extend(self._messages)
        payload_msgs.append(user_msg)

        self.status_changed.emit("busy", f"Thinking ({model})…")
        url = f"{self._config.ollama_url.rstrip('/')}/api/chat"
        req = urllib.request.Request(
            url,
            data=json.dumps({"model": model, "messages": payload_msgs, "stream": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        collected: list[str] = []
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                for raw_line in resp:
                    if self._cancelled:
                        break
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    obj = json.loads(line)
                    chunk = (obj.get("message") or {}).get("content") or ""
                    if chunk:
                        collected.append(chunk)
                        self.token_received.emit(chunk)

            output = "".join(collected).strip()
            self._messages.append(user_msg)
            self._messages.append({"role": "assistant", "content": output})

            self.turn_completed.emit(
                {
                    "conversation_id": self._session_id,
                    "prompt": prompt.strip(),
                    "response": output,
                    "tools": [],
                    "attachments": attachments,
                    "model": model,
                    "source": "tara-shell",
                }
            )
            self.response_finished.emit(output)
            self.status_changed.emit("ready", "TARA · Ollama (Local)")
        except urllib.error.URLError as exc:
            self.status_changed.emit("error", "Ollama offline")
            self.error_occurred.emit(f"Could not connect to local Ollama at {url}:\n{exc}")
        except Exception as exc:
            self.status_changed.emit("error", "Error")
            self.error_occurred.emit(f"Ollama error:\n{exc}")
