"""Dynamic discovery and factory for all installed AI agent backends."""

from __future__ import annotations

from PySide6.QtCore import QObject

from adapters.agy_adapter import AgyAdapter
from adapters.base import BaseAgentAdapter
from adapters.claude_adapter import ClaudeAdapter
from adapters.codex_adapter import CodexAdapter
from adapters.ollama_adapter import OllamaAdapter, fetch_ollama_models
from config import TaraConfig, find_cli_binary

ADAPTER_CLASSES: dict[str, type[BaseAgentAdapter]] = {
    "agy": AgyAdapter,
    "claude": ClaudeAdapter,
    "codex": CodexAdapter,
    "ollama": OllamaAdapter,
}


def detect_available_adapters(config: TaraConfig) -> list[tuple[str, str]]:
    """Return [(adapter_id, display_label), ...] for every backend installed on this machine."""
    found: list[tuple[str, str]] = []
    if config.resolved_agy_path():
        found.append(("agy", "Antigravity"))
    if find_cli_binary("claude"):
        found.append(("claude", "Claude Code"))
    if find_cli_binary("codex"):
        found.append(("codex", "Codex"))
    if find_cli_binary("ollama") or fetch_ollama_models(config.ollama_url):
        found.append(("ollama", "Ollama (Local)"))
    if not found:
        found.append(("agy", "Antigravity (Not Installed)"))
    return found


def create_adapter(
    adapter_id: str,
    config: TaraConfig,
    parent: QObject | None = None,
) -> BaseAgentAdapter:
    avail = detect_available_adapters(config)
    avail_ids = [a[0] for a in avail]

    chosen = adapter_id if adapter_id in ADAPTER_CLASSES and adapter_id in avail_ids else avail_ids[0]
    cls = ADAPTER_CLASSES.get(chosen, AgyAdapter)
    return cls(config, parent=parent)
