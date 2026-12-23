"""Universal, agent-agnostic terminal installer & configurator for Project TARA (stdlib-only)."""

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
CONFIG_FILE = TARA_HOME / "config.json"
VENV_DIR = REPO_ROOT / ".venv"
VENV_PYTHON = VENV_DIR / "Scripts" / "python.exe"
VENV_PYTHONW = VENV_DIR / "Scripts" / "pythonw.exe"
BRAIN_SERVER = REPO_ROOT / "servers" / "brain-mcp" / "server.py"
SCREEN_SERVER = REPO_ROOT / "servers" / "screen-mcp" / "server.py"
ROUTER_SERVER = REPO_ROOT / "servers" / "mcp-router" / "router_server.py"
SHELL_MAIN = REPO_ROOT / "shell" / "main.py"
REGISTRY_FILE = TARA_HOME / "mcp_registry.json"
RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"

os.system("")

CYAN = "\033[96m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
DIM = "\033[90m"
BOLD = "\033[1m"
RESET = "\033[0m"


def banner() -> None:
    print(f"""
{CYAN}{BOLD}╔══════════════════════════════════════════════════════════════╗
║                     ✦  PROJECT TARA  ✦                       ║
║    Agent-Agnostic Memory, Retrieval & Desktop AI Companion   ║
╚══════════════════════════════════════════════════════════════╝{RESET}
{DIM}Repo  : {REPO_ROOT}
Config: {CONFIG_FILE}{RESET}
""")


def ask(prompt: str, default: str = "") -> str:
    suffix = f" {DIM}[{default}]{RESET}" if default else ""
    val = input(f"{CYAN}?{RESET} {prompt}{suffix}: ").strip()
    return val if val else default


def ask_yn(prompt: str, default: bool = True) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        val = input(f"{CYAN}?{RESET} {prompt} {DIM}[{hint}]{RESET}: ").strip().lower()
        if not val:
            return default
        if val in ("y", "yes"):
            return True
        if val in ("n", "no"):
            return False


def step(num: int, title: str) -> None:
    print(f"\n{BOLD}{CYAN}[Step {num}] {title}{RESET}")
    print(f"{DIM}{'─' * 62}{RESET}")


def find_cli(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    home = Path.home()
    local_app = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
    roaming = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
    extras: dict[str, list[Path]] = {
        "agy": [local_app / "agy" / "bin" / "agy.exe"],
        "claude": [roaming / "npm" / "claude.cmd", local_app / "Programs" / "claude" / "claude.exe"],
        "codex": [roaming / "npm" / "codex.cmd"],
        "ollama": [local_app / "Programs" / "Ollama" / "ollama.exe"],
        "cursor": [local_app / "Programs" / "cursor" / "resources" / "app" / "bin" / "cursor.cmd"],
    }
    for cand in extras.get(name, []):
        if cand.exists():
            return str(cand)
    return ""


def discover_obsidian_vaults() -> list[Path]:
    """Discover Obsidian vaults generically via Obsidian's standard %APPDATA%/obsidian/obsidian.json."""
    roaming = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    obs_json = roaming / "obsidian" / "obsidian.json"
    vaults: list[Path] = []
    if obs_json.exists():
        try:
            data = json.loads(obs_json.read_text(encoding="utf-8", errors="replace"))
            for v in (data.get("vaults") or {}).values():
                if isinstance(v, dict) and v.get("path"):
                    vp = Path(v["path"])
                    if vp.exists():
                        vaults.append(vp)
        except Exception:
            pass
    return vaults


def setup_venv() -> bool:
    if not VENV_PYTHON.exists():
        print(f"  Creating virtual environment at {VENV_DIR}…")
        if subprocess.call([sys.executable, "-m", "venv", str(VENV_DIR)]) != 0:
            print(f"{RED}  Failed to create virtual environment.{RESET}")
            return False
    else:
        print(f"  {GREEN}✓{RESET} Existing virtual environment found.")

    print("  Installing Python dependencies…")
    rc = subprocess.call(
        [str(VENV_PYTHON), "-m", "pip", "install", "-q", "-r", str(REPO_ROOT / "requirements.txt")]
    )
    if rc != 0:
        print(f"{RED}  pip install failed.{RESET}")
        return False
    print(f"  {GREEN}✓{RESET} Dependencies ready.")
    return True


def _upsert_json_mcp_file(
    path: Path,
    python_exe: Path,
    brain_py: Path,
    screen_py: Path | None = None,
    router_py: Path | None = None,
) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    data: dict = {"mcpServers": {}}
    if path.exists():
        raw = path.read_text(encoding="utf-8-sig").strip()
        if raw:
            try:
                loaded = json.loads(raw)
                if isinstance(loaded, dict):
                    data = loaded
            except json.JSONDecodeError:
                shutil.copy2(path, path.with_suffix(".json.bak"))
    servers = data.setdefault("mcpServers", {})
    servers["tara-brain"] = {
        "command": str(python_exe),
        "args": [str(brain_py)],
        "env": {"TARA_CONFIG": str(CONFIG_FILE)},
    }
    if screen_py and screen_py.exists():
        servers["tara-screen"] = {
            "command": str(python_exe),
            "args": [str(screen_py)],
        }
    if router_py and router_py.exists():
        servers["tara-router"] = {
            "command": str(python_exe),
            "args": [str(router_py)],
            "env": {"TARA_MCP_REGISTRY": str(REGISTRY_FILE)},
        }
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return True


def _import_dormant_mcps(source_cfg: Path, prune: bool) -> list[str]:
    sys.path.insert(0, str(REPO_ROOT / "servers" / "mcp-router"))
    from registry import import_from_mcp_config

    res = import_from_mcp_config(source_cfg, REGISTRY_FILE, prune_source_to_core=prune)
    return list(res.get("imported") or [])


def register_detected_mcp_clients(
    python_exe: Path,
    brain_py: Path,
    screen_py: Path | None = None,
    router_py: Path | None = None,
) -> list[str]:
    """Detect all installed AI IDEs & CLIs and let the user connect TARA MCPs to any/all of them."""
    home = Path.home()
    roaming = Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming")))
    registered: list[str] = []

    use_lazy_prune = ask_yn(
        "Enable Lean Lazy-MCP Mode? (Moves heavy MCPs into ~/.tara/mcp_registry.json so they stay dormant until TARA needs them — much faster!)",
        default=True,
    )

    json_targets: list[tuple[str, Path, bool]] = [
        (
            "Cursor IDE",
            home / ".cursor" / "mcp.json",
            bool(find_cli("cursor") or (home / ".cursor").exists()),
        ),
        (
            "Claude Code",
            home / ".claude.json",
            bool(find_cli("claude") or (home / ".claude").exists()),
        ),
        (
            "Antigravity / Gemini CLI",
            home / ".gemini" / "config" / "mcp_config.json",
            bool(find_cli("agy") or (home / ".gemini").exists()),
        ),
        (
            "Claude Desktop",
            roaming / "Claude" / "claude_desktop_config.json",
            (roaming / "Claude").exists(),
        ),
    ]

    for label, cfg_path, detected in json_targets:
        if not detected:
            continue
        if ask_yn(f"Connect TARA MCPs ('tara-brain', 'tara-screen', 'tara-router') to {BOLD}{label}{RESET} ({cfg_path})?", default=True):
            if cfg_path.exists():
                imported = _import_dormant_mcps(cfg_path, prune=use_lazy_prune)
                if imported:
                    mode_note = "moved to dormant registry" if use_lazy_prune else "copied to dormant registry"
                    print(f"  {CYAN}→{RESET} {len(imported)} MCPs {mode_note}: {', '.join(imported)}")
            if _upsert_json_mcp_file(cfg_path, python_exe, brain_py, screen_py, router_py):
                print(f"  {GREEN}✓{RESET} Connected to {label}")
                registered.append(label)

    codex_bin = find_cli("codex")
    if codex_bin and ask_yn(f"Connect TARA MCPs to {BOLD}OpenAI Codex{RESET}?", default=True):
        for sname, spath, extra_env in [
            ("tara-brain", brain_py, f"TARA_CONFIG={CONFIG_FILE}"),
            ("tara-screen", screen_py, ""),
            ("tara-router", router_py, f"TARA_MCP_REGISTRY={REGISTRY_FILE}"),
        ]:
            if not spath or not spath.exists():
                continue
            subprocess.run([codex_bin, "mcp", "remove", sname], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            cmd = [codex_bin, "mcp", "add", sname]
            if extra_env:
                cmd += ["--env", extra_env]
            cmd += ["--", str(python_exe), str(spath)]
            subprocess.call(cmd)
        print(f"  {GREEN}✓{RESET} Connected to OpenAI Codex")
        registered.append("OpenAI Codex")

    return registered


def configure_windows_startup(enable: bool) -> None:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE | winreg.KEY_READ
        ) as key:
            if enable:
                cmd = f'"{VENV_PYTHONW}" "{SHELL_MAIN}"'
                winreg.SetValueEx(key, "ProjectTARA", 0, winreg.REG_SZ, cmd)
                print(f"  {GREEN}✓{RESET} Enabled Windows Startup for ProjectTARA.")
            else:
                try:
                    winreg.DeleteValue(key, "ProjectTARA")
                except FileNotFoundError:
                    pass
    except OSError as exc:
        print(f"{YELLOW}  Could not update Windows Startup registry: {exc}{RESET}")


def run_initial_index() -> None:
    print("  Building Brain search index & exporting agent chat transcripts to Markdown…")
    code = (
        "import sys, json; "
        f"sys.path.insert(0, r'{REPO_ROOT / 'servers' / 'brain-mcp'}'); "
        "from brain_service import BrainService; "
        "svc = BrainService.from_config(); "
        "print(json.dumps(svc.rebuild_index(), indent=2))"
    )
    proc = subprocess.run(
        [str(VENV_PYTHON), "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode == 0:
        print(f"  {GREEN}✓{RESET} Brain synced:\n{DIM}{proc.stdout.strip()}{RESET}")
    else:
        print(f"{YELLOW}  Sync warning: {proc.stderr.strip()}{RESET}")


def main() -> int:
    banner()

    # Step 1: Discover all installed AI engines
    step(1, "Choose Default AI Engine for TARA's Floating Shell")
    engines: list[tuple[str, str, str]] = []
    for eid, label in [
        ("claude", "Claude Code CLI"),
        ("codex", "OpenAI Codex CLI"),
        ("agy", "Antigravity CLI"),
        ("ollama", "Ollama (Local / Offline)"),
    ]:
        path = find_cli(eid)
        if path:
            engines.append((eid, label, path))

    if engines:
        print("  Detected AI engines on your system (you can switch anytime inside TARA):")
        for i, (eid, label, path) in enumerate(engines, 1):
            print(f"    {BOLD}{i}{RESET}. {label:<26} {DIM}({path}){RESET}")
        idx_str = ask(f"Select default engine (1-{len(engines)})", "1")
        try:
            chosen_idx = max(0, min(len(engines) - 1, int(idx_str) - 1))
        except ValueError:
            chosen_idx = 0
        active_adapter = engines[chosen_idx][0]
    else:
        print(f"  {YELLOW}No supported CLI engine found on PATH yet (install Claude Code, Codex, Antigravity, or Ollama).{RESET}")
        active_adapter = "agy"

    # Step 2: Folder-agnostic Brain folder discovery (Obsidian vaults via %APPDATA% OR plain folder)
    step(2, "Configure TARA's Markdown Brain Folder (No Obsidian Required)")
    vaults = discover_obsidian_vaults()
    plain_default = Path.home() / "TARA-Brain"

    options: list[tuple[str, Path, str]] = []
    for vp in vaults:
        sub = "00 - AGENTS/TARA" if (vp / "00 - AGENTS").exists() else "TARA"
        options.append((f"Obsidian Vault: {vp.name}", vp, sub))
    options.append(("Plain Markdown Folder (read in any editor)", plain_default, ""))

    for i, (label, path, _) in enumerate(options, 1):
        print(f"    {BOLD}{i}{RESET}. {label}  {DIM}({path}){RESET}")
    print(f"    {BOLD}{len(options) + 1}{RESET}. Custom Folder Path")

    b_choice = ask(f"Select option (1-{len(options) + 1})", "1")
    try:
        b_idx = int(b_choice) - 1
    except ValueError:
        b_idx = 0

    if 0 <= b_idx < len(options):
        brain_root = str(options[b_idx][1])
        agent_write_subdir = ask("Subfolder for TARA's own memory/chat files", options[b_idx][2])
    else:
        brain_root = ask("Enter full path to Brain folder", str(plain_default))
        agent_write_subdir = ask("Subfolder for TARA writes (blank = root of folder)", "")

    # Step 3: Workspace & Transcript Sync
    step(3, "Workspace & Cross-Agent Chat History Sync")
    workspace_dir = ask("Default working directory", str(Path(brain_root)))
    sync_claude = ask_yn("Sync & export Claude Code conversations to Markdown?", default=(Path.home() / ".claude").exists())
    sync_codex = ask_yn("Sync & export OpenAI Codex conversations to Markdown?", default=(Path.home() / ".codex").exists())
    sync_ag = ask_yn("Sync & export Antigravity conversations to Markdown?", default=(Path.home() / ".gemini" / "antigravity").exists())
    effort = ask("Default reasoning effort for fast responses (low / none / medium / high)", "low")
    if effort not in ("none", "low", "medium", "high"):
        effort = "low"
    stt_model = ask("Local Whisper dictation model (large-v3-turbo / distil-large-v3 / small / base)", "large-v3-turbo")
    if stt_model not in ("large-v3-turbo", "distil-large-v3", "small", "base"):
        stt_model = "large-v3-turbo"
    show_orb = ask_yn("Show subtle 38px floating spark orb on desktop?", default=True)

    # Step 4: Python venv
    step(4, "Python Virtual Environment & Dependencies")
    if not setup_venv():
        return 1

    # Step 5: Write ~/.tara/config.json
    step(5, "Save Configuration (~/.tara/config.json)")
    TARA_HOME.mkdir(parents=True, exist_ok=True)
    (TARA_HOME / "captures").mkdir(parents=True, exist_ok=True)
    Path(brain_root).mkdir(parents=True, exist_ok=True)

    cfg = {
        "brain_root": brain_root,
        "agent_write_subdir": agent_write_subdir,
        "db_path": str(TARA_HOME / "brain.db"),
        "active_adapter": active_adapter,
        "agy_path": find_cli("agy"),
        "model": "",
        "reasoning_effort": effort,
        "ollama_url": "http://127.0.0.1:11434",
        "workspace_dir": workspace_dir,
        "agent_mode": "auto",
        "show_floating_orb": show_orb,
        "record_audio": False,
        "audio_device": "",
        "recording_fps": 15,
        "stt_model": stt_model,
        "sync_antigravity_transcripts": sync_ag,
        "sync_claude_transcripts": sync_claude,
        "sync_codex_transcripts": sync_codex,
        "last_conversation_id": "",
    }
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    print(f"  {GREEN}✓{RESET} Saved {CONFIG_FILE}")

    # Step 6: Connect TARA MCP servers across all detected IDEs & CLIs
    step(6, "Connect TARA MCPs & Optional Lazy-MCP Router")
    connected = register_detected_mcp_clients(VENV_PYTHON, BRAIN_SERVER, SCREEN_SERVER, ROUTER_SERVER)

    # Step 7: Build Brain index & export Markdown transcripts
    step(7, "Build Unified Brain Index & Export Chat Markdown Files")
    run_initial_index()

    # Step 8: Windows startup
    step(8, "Windows Startup")
    configure_windows_startup(ask_yn("Launch Project TARA automatically on Windows startup?", default=True))

    print(f"""
{GREEN}{BOLD}══════════════════════════════════════════════════════════════
  ✦  Project TARA is ready!
══════════════════════════════════════════════════════════════{RESET}
  Default Engine : {active_adapter}
  Brain Folder   : {brain_root}
  Write Subdir   : {agent_write_subdir or '(root)'}
  MCP Connected  : {', '.join(connected) if connected else 'None selected'}
  Voice Dictation: faster-whisper ({stt_model}, manual start/stop)
  Hotkeys        : Ctrl+Shift+Space (Summon) · Ctrl+Shift+D (Dictate) · Ctrl+Shift+S (Snip) · Ctrl+Shift+R (Record)
""")

    if ask_yn("Launch Project TARA now?", default=True):
        subprocess.Popen([str(VENV_PYTHONW), str(SHELL_MAIN)], cwd=str(REPO_ROOT))
        print(f"  {GREEN}✓{RESET} TARA launched!")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
