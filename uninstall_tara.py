"""Clean uninstaller for Project TARA (stops app, removes startup, MCP entries, ~/.tara, .venv).

Preserves your personal Markdown notes in your Brain/Obsidian folder AND preserves the TARA source code.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import winreg
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
TARA_HOME = Path.home() / ".tara"
VENV_DIR = REPO_ROOT / ".venv"
RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
TARA_MCP_NAMES = ("tara-brain", "tara-screen", "tara-router")


def stop_running_tara() -> None:
    cmd = (
        "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe' OR Name='python.exe'\" "
        "| Where-Object { $_.CommandLine -like '*TARA*shell*main.py*' -or $_.ExecutablePath -like '*\\TARA\\.venv\\*' } "
        "| ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", cmd], check=False)
    print("  [OK] Stopped any running TARA processes.")


def remove_startup_entry() -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE) as key:
            for name in ("ProjectTARA", "AntigravityCopilot"):
                try:
                    winreg.DeleteValue(key, name)
                    print(f"  [OK] Removed Windows Startup entry: {name}")
                except FileNotFoundError:
                    pass
    except OSError:
        pass


def restore_or_clean_mcp_configs() -> None:
    home = Path.home()
    roaming = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
    targets = [
        home / ".cursor" / "mcp.json",
        home / ".claude.json",
        home / ".gemini" / "config" / "mcp_config.json",
        roaming / "Claude" / "claude_desktop_config.json",
    ]
    for path in targets:
        if not path.exists():
            continue
        backup = path.with_suffix(".pre_tara_router.json.bak")
        if backup.exists():
            # Restore original user MCP servers before cleaning TARA entries
            shutil.copy2(backup, path)
            backup.unlink(missing_ok=True)
            print(f"  [OK] Restored pre-router MCP backup for {path}")

        try:
            raw = path.read_text(encoding="utf-8-sig").strip()
            if not raw:
                continue
            data = json.loads(raw)
            servers = data.get("mcpServers")
            if isinstance(servers, dict):
                changed = False
                for name in TARA_MCP_NAMES:
                    if name in servers:
                        servers.pop(name, None)
                        changed = True
                if changed:
                    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
                    print(f"  [OK] Removed TARA MCP entries from {path}")
        except Exception as exc:
            print(f"  [WARN] Could not clean {path}: {exc}")

    codex = shutil.which("codex") or str(roaming / "npm" / "codex.cmd")
    if Path(codex).exists():
        for name in TARA_MCP_NAMES:
            subprocess.run([codex, "mcp", "remove", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("  [OK] Removed TARA MCP entries from OpenAI Codex.")


def remove_runtime_dirs() -> None:
    for d in (TARA_HOME, VENV_DIR):
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
            print(f"  [OK] Removed {d}")


def main() -> int:
    print("\nUninstalling Project TARA runtime (preserving source code and your Brain Markdown notes)…\n")
    stop_running_tara()
    remove_startup_entry()
    restore_or_clean_mcp_configs()
    remove_runtime_dirs()
    print("\nDone! Project TARA has been cleanly uninstalled. Re-run install.bat anytime to install fresh.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
