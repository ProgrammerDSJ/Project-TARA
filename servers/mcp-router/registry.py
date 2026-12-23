"""Registry loader & importer for dormant MCP servers (~/.tara/mcp_registry.json)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

TARA_HOME = Path.home() / ".tara"
DEFAULT_REGISTRY_PATH = TARA_HOME / "mcp_registry.json"

CORE_ALWAYS_ON = {"tara-brain", "tara-screen", "tara-router"}

KNOWN_DESCRIPTIONS: dict[str, str] = {
    "blender": "3D modeling, Blender scene scripting, 3D/image/video generation, rigging, and rendering.",
    "filmcraft": "Video editing, timeline/sequence inspection, media import, frame rendering, and FilmCraft UI automation.",
    "graphify": "Codebase dependency graph queries, PR impact analysis, communities, and import cycle detection.",
    "context7": "Up-to-date official documentation lookup for programming libraries and frameworks.",
    "filesystem": "Extended local file and directory reading, writing, moving, and tree inspection.",
    "browseros-neo": "Control the user's real authenticated BrowserOS Neo browser tabs, logins, and live web actions.",
    "github": "GitHub repositories, issues, pull requests, and Actions workflows.",
    "notion": "Search, read, and update Notion pages and databases.",
}


def resolve_registry_path(override: Path | None = None) -> Path:
    if override is not None:
        return Path(override)
    env_p = os.environ.get("TARA_MCP_REGISTRY", "").strip()
    return Path(env_p) if env_p else DEFAULT_REGISTRY_PATH


def load_registry(path: Path | None = None) -> dict[str, dict[str, Any]]:
    reg_file = resolve_registry_path(path)
    if not reg_file.exists():
        return {}
    try:
        raw = json.loads(reg_file.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict):
            return raw.get("modules", raw) if "modules" in raw else raw
    except Exception:
        pass
    return {}


def save_registry(modules: dict[str, dict[str, Any]], path: Path | None = None) -> Path:
    reg_file = resolve_registry_path(path)
    reg_file.parent.mkdir(parents=True, exist_ok=True)
    reg_file.write_text(
        json.dumps({"modules": modules}, indent=2) + "\n",
        encoding="utf-8",
    )
    return reg_file


def import_from_mcp_config(
    mcp_config_path: Path,
    registry_path: Path | None = None,
    *,
    prune_source_to_core: bool = False,
) -> dict[str, Any]:
    """Import non-core MCP servers from a standard mcpServers JSON file into ~/.tara/mcp_registry.json."""
    if not mcp_config_path.exists():
        return {"imported": [], "skipped": []}

    raw = json.loads(mcp_config_path.read_text(encoding="utf-8-sig"))
    servers = raw.get("mcpServers") or {}
    modules = load_registry(registry_path)

    imported: list[str] = []
    skipped: list[str] = []

    for name, cfg in list(servers.items()):
        if name in CORE_ALWAYS_ON or not isinstance(cfg, dict):
            skipped.append(name)
            continue

        transport = "http" if (cfg.get("url") or cfg.get("serverUrl")) else "stdio"
        entry: dict[str, Any] = {
            "transport": transport,
            "description": cfg.get("description")
            or KNOWN_DESCRIPTIONS.get(name.lower(), f"On-demand MCP module '{name}'."),
            "idle_timeout_sec": 600,
        }
        if transport == "stdio":
            entry["command"] = cfg.get("command", "")
            entry["args"] = cfg.get("args") or []
            if cfg.get("env"):
                entry["env"] = cfg["env"]
        else:
            entry["url"] = cfg.get("url") or cfg.get("serverUrl")
            if cfg.get("headers"):
                entry["headers"] = cfg["headers"]

        modules[name] = entry
        imported.append(name)

    save_registry(modules, registry_path)

    if prune_source_to_core and imported:
        backup = mcp_config_path.with_suffix(".pre_tara_router.json.bak")
        if not backup.exists():
            backup.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
        # Keep core always-on servers + HTTP/SSE servers (only prune heavy local stdio servers into lazy router)
        pruned = {
            k: v
            for k, v in servers.items()
            if k in CORE_ALWAYS_ON or (isinstance(v, dict) and (v.get("url") or v.get("serverUrl")))
        }
        raw["mcpServers"] = pruned
        mcp_config_path.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")

    return {"imported": imported, "skipped": skipped}
