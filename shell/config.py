"""Configuration management for Project TARA (stored outside repo in ~/.tara/config.json)."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SHELL_DIR = Path(__file__).resolve().parent
TARA_HOME = Path.home() / ".tara"
CONFIG_FILE = TARA_HOME / "config.json"
CAPTURES_DIR = TARA_HOME / "captures"


def find_cli_binary(name: str) -> str | None:
    """Locate an installed agent CLI binary across PATH and common Windows user dirs."""
    found = shutil.which(name)
    if found:
        return found
    home = Path.home()
    local_app = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
    roaming = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))

    extra_candidates: dict[str, list[Path]] = {
        "agy": [local_app / "agy" / "bin" / "agy.exe"],
        "claude": [
            roaming / "npm" / "claude.cmd",
            local_app / "Programs" / "claude" / "claude.exe",
            home / ".local" / "bin" / "claude.exe",
        ],
        "codex": [roaming / "npm" / "codex.cmd"],
        "ollama": [local_app / "Programs" / "Ollama" / "ollama.exe"],
    }
    for cand in extra_candidates.get(name, []):
        if cand.exists():
            return str(cand)
    return None


def find_agy_binary() -> str | None:
    return find_cli_binary("agy")


@dataclass
class TaraConfig:
    brain_root: str = str(Path.home() / "TARA-Brain")
    agent_write_subdir: str = ""
    db_path: str = str(TARA_HOME / "brain.db")
    active_adapter: str = "auto"  # agy | claude | codex | ollama | auto
    agy_path: str = ""
    model: str = ""
    reasoning_effort: str = "low"  # none | low | medium | high
    ollama_url: str = "http://127.0.0.1:11434"
    workspace_dir: str = str(Path.home())
    agent_mode: str = "auto"  # auto | accept-edits | plan
    show_floating_orb: bool = True
    record_audio: bool = False
    audio_device: str = ""
    recording_fps: int = 15
    stt_model: str = "large-v3-turbo"  # large-v3-turbo | distil-large-v3 | small | base
    prewarm_stt: bool = True
    voice_clean_enabled: bool = True
    voiceprint_enabled: bool = True
    voiceprint_threshold: float = 0.55
    wake_word_enabled: bool = True
    wake_phrase: str = "Hey TARA"
    wake_threshold: float = 0.25
    wake_auto_dictate: bool = True
    sync_antigravity_transcripts: bool = True
    sync_claude_transcripts: bool = True
    sync_codex_transcripts: bool = True
    last_conversation_id: str = ""

    def resolved_agy_path(self) -> str | None:
        if self.agy_path and Path(self.agy_path).exists():
            return self.agy_path
        return find_cli_binary("agy")


def load_config() -> TaraConfig:
    CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
    if not CONFIG_FILE.exists():
        return TaraConfig()
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        valid = set(TaraConfig.__dataclass_fields__.keys())
        return TaraConfig(**{k: v for k, v in raw.items() if k in valid})
    except Exception:
        return TaraConfig()


def save_config(cfg: TaraConfig) -> None:
    TARA_HOME.mkdir(parents=True, exist_ok=True)
    CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(asdict(cfg), indent=2), encoding="utf-8")
