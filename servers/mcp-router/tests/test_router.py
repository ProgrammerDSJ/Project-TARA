"""Automated tests for Project TARA Lazy MCP Router (`tara-router`)."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

_ROUTER_DIR = Path(__file__).resolve().parents[1]
if str(_ROUTER_DIR) not in sys.path:
    sys.path.insert(0, str(_ROUTER_DIR))

import registry
import router_server


def test_mcp_router_registers_three_compact_tools() -> None:
    names = sorted(t.name for t in router_server.mcp._tool_manager.list_tools())
    assert names == ["mcp_call_module", "mcp_inspect_module", "mcp_list_modules"]


def test_import_from_mcp_config_and_prune(tmp_path: Path) -> None:
    mcp_cfg = tmp_path / "mcp_config.json"
    mcp_cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "tara-brain": {"command": "python", "args": ["brain.py"]},
                    "tara-screen": {"command": "python", "args": ["screen.py"]},
                    "blender": {"command": "uvx", "args": ["blender-mcp"]},
                    "context7": {"command": "npx", "args": ["@upstash/context7-mcp"]},
                }
            }
        ),
        encoding="utf-8",
    )
    reg_file = tmp_path / "mcp_registry.json"
    res = registry.import_from_mcp_config(mcp_cfg, reg_file, prune_source_to_core=True)
    assert set(res["imported"]) == {"blender", "context7"}
    assert set(res["skipped"]) == {"tara-brain", "tara-screen"}

    # Verify pruned source keeps only core always-on servers + created backup
    pruned = json.loads(mcp_cfg.read_text(encoding="utf-8"))
    assert set(pruned["mcpServers"].keys()) == {"tara-brain", "tara-screen"}
    assert mcp_cfg.with_suffix(".pre_tara_router.json.bak").exists()

    # Verify registry has descriptions
    loaded = registry.load_registry(reg_file)
    assert "3D modeling" in loaded["blender"]["description"]


def test_lazy_wake_inspect_and_call_real_child_mcp(tmp_path: Path) -> None:
    """Spin up a real child MCP (tara-screen) lazily through LazyMCPManager and invoke a tool."""
    screen_server = Path(__file__).resolve().parents[2] / "screen-mcp" / "server.py"
    reg_file = tmp_path / "mcp_registry.json"
    registry.save_registry(
        {
            "demo-screen": {
                "transport": "stdio",
                "command": sys.executable,
                "args": [str(screen_server)],
                "description": "Read-only screen test child MCP",
                "idle_timeout_sec": 300,
            }
        },
        reg_file,
    )

    mgr = router_server.LazyMCPManager(reg_file)
    mods = mgr.list_modules()
    assert len(mods) == 1 and mods[0]["status"] == "sleeping"

    inspected = mgr.inspect_module("demo-screen")
    tool_names = [t["name"] for t in inspected["tools"]]
    assert "screen_get_context" in tool_names
    assert mgr.list_modules()[0]["status"] == "running"

    called = mgr.call_module("demo-screen", "screen_get_clipboard", {})
    assert called["is_error"] is False
    assert len(called["content"]) >= 1

    mgr.close_module("demo-screen")
    assert mgr.list_modules()[0]["status"] == "sleeping"
