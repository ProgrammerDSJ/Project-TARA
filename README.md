# ✦ Project TARA

> **Local-first, agent-agnostic desktop AI companion, event-sourced Markdown Brain, lazy MCP router, and OS automation stack for Windows.**

**Project TARA** is not another locked-in AI model — she is the **local desktop shell, persistent memory layer, screen awareness engine, and modular MCP backbone** that works with whichever AI agent you already use: **Antigravity (`agy`), Claude Code (`claude`), OpenAI Codex (`codex`), Cursor IDE, or local offline Ollama**.

Every memory, observation, rule, and chat transcript is stored locally in **plain Markdown (`.md`)** — works seamlessly with **Obsidian** *or* **any ordinary folder** on your machine (readable in Antigravity's Markdown viewer, VS Code, or any editor).

---

## Why Project TARA?

1. **Agent-Agnostic & Open Source:** Switch live between **Antigravity, Claude Code, OpenAI Codex, and local Ollama** inside one floating Spotlight-style HUD — and share the exact same memory & tools across **Cursor, Claude Code, Codex, and Antigravity**.
2. **Human-Readable, Event-Sourced Brain (`tara-brain`):** Backed by an immutable append-only SQLite WAL event ledger (`events`) + instant FTS5 full-text search + automatic Markdown projections (`Daily/`, `Chats/`, `Knowledge/`). Nothing is silently overwritten; every index can be rebuilt in seconds.
3. **Zero Token Bloat with Lazy MCP Routing (`tara-router`):** Heavy MCP servers (`blender`, `filmcraft`, `graphify`, `context7`, `filesystem`, etc.) stay **dormant (0 RAM, 0 startup time, 0 schema tokens)** in `~/.tara/mcp_registry.json` until TARA chooses to wake and call them via 3 compact tools.
4. **Instant Read-Only Screen Awareness (`tara-screen`):** Reads active windows, browser URLs, semantic Windows UI Automation (UIA) control trees, visible text, and clipboard state in ~15–80ms — no expensive screenshot-click loops required.
5. **100% Local Voice Stack (`voice/`):** Always-on **`"Hey TARA!"` wake-word listener** (`sherpa-onnx` Zipformer KWS, ~3% CPU), **WeSpeaker ResNet34-LM** local voiceprint lock (`~/.tara/voiceprint.npy`), incremental **GTCRN** neural speech denoising, and startup-prewarmed `faster-whisper` (`large-v3-turbo` CUDA 12 + CPU fallback) — zero cloud STT API keys, zero background TV/speaker bleed.
6. **Clean Code vs. Data Separation:** All personal config, databases, and captures stay in `~/.tara/` and your chosen Brain folder — never inside the repository.

---

## Architecture Overview

```text
  ┌─────────────────────────────────────────────────────────────────────┐
  │                 TARA Desktop Shell (PySide6 HUD)                    │
  │  • Warm charcoal Spotlight chat UI + tiny floating spark orb        │
  │  • Pluggable Adapters: Antigravity | Claude Code | Codex | Ollama   │
  │  • Live real-time dictation (faster-whisper large-v3-turbo)         │
  │  • Region snip, screen recording, Ctrl+V image paste, code copy     │
  └──────────────────────────────┬──────────────────────────────────────┘
                                 │ MCP (also shared with Cursor, Claude Code, Codex, Antigravity)
        ┌────────────────────────┼────────────────────────┐
        ▼                        ▼                        ▼
┌───────────────┐      ┌──────────────────┐     ┌──────────────────┐
│  tara-brain   │      │   tara-screen    │     │   tara-router    │
│ Event-Sourced │      │ Strictly Read-   │     │ Lazy On-Demand   │
│ Memory + FTS5 │      │ Only Win32 + UIA │     │ MCP Wake & Proxy │
│ + Chat Sync   │      │ + Clipboard      │     │ (3 compact tools)│
└───────┬───────┘      └──────────────────┘     └────────┬─────────┘
        │                                                │ wakes on demand
        ▼                                                ▼
  ~/.tara/brain.db +                               Dormant MCPs
  Any Folder / Obsidian Vault                      (Blender, Context7,
  ├── Daily/YYYY-MM-DD.md                           FilmCraft, Graphify, ...)
  ├── Chats/<agent>/*.md
  └── Knowledge/Facts.md & Rules.md
```

---

## Repository Structure

```text
Project-TARA/
├── install_tara.py             # Interactive terminal installer (auto-discovers CLIs, IDEs & vaults)
├── install.bat                 # Windows one-click installer launcher
├── uninstall_tara.py           # Clean uninstaller (preserves source code & personal Markdown notes)
├── uninstall.bat               # Windows one-click uninstaller launcher
├── launch.bat                  # Single-instance windowless launcher
├── launch_debug.bat            # Console debug launcher
├── requirements.txt            # Python dependencies (PySide6, MCP, UIA, faster-whisper + CUDA 12)
├── shell/                      # TARA Spotlight HUD, hotkeys, capture & pluggable agent adapters
│   ├── main.py                 # App controller, tray icon, single-instance mutex, background sync
│   ├── ui_floating.py          # Warm charcoal Spotlight window, floating orb, recording badge, Settings
│   ├── chat_widgets.py         # Right-aligned bubbles, throttled streaming, native CodeBlockCards
│   ├── capture.py              # Region snip overlay, fullscreen capture & ffmpeg screen recorder
│   ├── hotkeys.py              # Native Win32 global hotkeys
│   ├── startup.py              # Windows HKCU Run startup helper
│   ├── config.py               # ~/.tara/config.json loader/saver
│   └── adapters/               # Pluggable AI backends
│       ├── base.py             # BaseAgentAdapter interface
│       ├── adapter_registry.py # Dynamic CLI/local LLM discovery
│       ├── agy_adapter.py      # Warm persistent Antigravity CLI (`agy`) adapter
│       ├── claude_adapter.py   # Claude Code CLI (`claude`) adapter
│       ├── codex_adapter.py    # OpenAI Codex CLI (`codex`) adapter
│       └── ollama_adapter.py   # Local offline Ollama HTTP adapter
├── servers/
│   ├── brain-mcp/              # Phase 1: Event-sourced memory, vault search & multi-agent chat ingest
│   ├── screen-mcp/             # Phase 2: Strictly read-only Win32 + Windows UIA screen awareness
│   └── mcp-router/             # Lazy on-demand stdio MCP router (timeout-guarded JSON-RPC 2.0)
└── voice/                      # Phase 2.1–2.4: 'Hey TARA!' wake word, GTCRN denoiser, WeSpeaker voiceprint lock & live Whisper dictation
```

---

## Quick Start (Windows 10 / 11)

### Prerequisites
- **Python 3.11+** (`python` on `PATH`)
- At least one supported AI backend installed:
  - **Antigravity CLI (`agy`)**, **Claude Code (`claude`)**, **OpenAI Codex (`codex`)**, or **Ollama** (local/offline)
- *(Optional)* **FFmpeg** on `PATH` for MP4 screen recordings
- *(Optional)* **NVIDIA GPU** for ultra-fast CUDA 12 `large-v3-turbo` voice dictation (falls back cleanly to CPU `int8` if no GPU is found)

### Install via Interactive Terminal Configurator
```powershell
git clone https://github.com/ProgrammerDSJ/Project-TARA.git
cd Project-TARA
.\install.bat
```
Or directly in PowerShell:
```powershell
python install_tara.py
```

The installer walks you through:
1. Auto-detecting your installed AI engines (`Claude Code`, `Codex`, `Antigravity`, `Ollama`) and letting you pick your default.
2. Choosing your **Markdown Brain folder** (auto-discovers Obsidian vaults via `%APPDATA%\obsidian\obsidian.json`, or creates a plain `~/TARA-Brain` folder with zero Obsidian dependency).
3. Creating an isolated `.venv` and installing dependencies.
4. Connecting `tara-brain`, `tara-screen`, and `tara-router` across detected clients (**Cursor IDE**, **Claude Code**, **OpenAI Codex**, **Antigravity**, **Claude Desktop**), with optional **Lean Lazy-MCP Mode** to keep heavy MCPs dormant.
5. Indexing your notes and past conversations across Antigravity, Claude Code, and Codex.
6. Optional silent Windows Startup registration.

### Clean Uninstall
Double-click `uninstall.bat` (or run `python uninstall_tara.py`). It cleanly removes runtime files (`~/.tara`, `.venv`, startup entry, and MCP config entries) while **preserving this repository and all your personal Markdown notes**.

---

## Global Hotkeys

| Hotkey | Action |
| :--- | :--- |
| `Ctrl + Shift + Space` | Summon / dismiss TARA |
| `Ctrl + Shift + D` | Start / stop live voice dictation |
| `Ctrl + Shift + S` | Region snip screenshot |
| `Ctrl + Shift + R` | Start / stop screen recording |
| `Ctrl + V` *(in composer)* | Paste images directly from WhatsApp, browsers, or Snipping Tool |
| `Esc` | Dismiss TARA window |

---

## Included MCP Servers

| Server | Tools | Purpose |
| :--- | :--- | :--- |
| **`tara-brain`** | `brain_observe`, `brain_update_fact`, `brain_search`, `brain_search_chats`, `brain_get_chat`, `brain_timeline`, `brain_read`, `brain_rebuild_index` | Append-only event-sourced memory ledger, FTS5 search across Markdown notes + multi-agent chats, and readable `.md` projections. |
| **`tara-screen`** | `screen_get_context`, `screen_read_ui_tree`, `screen_extract_text`, `screen_capture`, `screen_get_clipboard` | Strictly read-only Win32 + Windows UI Automation screen/window awareness and on-demand capture. |
| **`tara-router`** | `mcp_list_modules`, `mcp_inspect_module`, `mcp_call_module` | Keeps heavy MCP servers dormant until needed, waking them on demand and sleeping them after idle timeout. |

---

## Roadmap

- [x] **Phase 0 — Foundation & Multi-Agent Shell:** Spotlight HUD, pluggable adapters (`Antigravity`, `Claude Code`, `Codex`, `Ollama`), universal terminal installer, warm persistent `agy` session, lazy MCP router.
- [x] **Phase 1 — `tara-brain` MCP:** Append-only SQLite event store, unified FTS5 retrieval, multi-agent transcript ingestion & Markdown export (`Daily/`, `Chats/`, `Knowledge/`).
- [x] **Phase 2 — `tara-screen` MCP:** Fast, strictly read-only Win32 + Windows UIA accessibility tree, text extraction, browser URL detection, and clipboard inspection.
- [x] **Phase 2.1 — Live Local Voice Dictation:** Manual start/stop real-time `faster-whisper` (`large-v3-turbo` CUDA 12 + CPU fallback) with rolling commit buffer and silence gating.
- [x] **Phase 2.2 — Self-Hiding Capture & Window/Tab Snip Chooser:** Apply Windows `WDA_EXCLUDEFROMCAPTURE` so TARA is invisible to every screenshot/recording, ignore TARA's own PID when capturing the active window behind her, and add hover-to-pick window/tab snipping.
- [x] **Phase 2.3 — Voice Cleaning & Voiceprint Lock:** Startup STT/denoiser/verifier pre-warm (0ms mic start), real-time incremental high-pass + **GTCRN** neural denoising + soft voice leveling (`voice/audio_cleaner.py`), and 15-second **WeSpeaker ResNet34-LM** local voiceprint enrollment & live verification gate (`~/.tara/voiceprint.npy`) so TARA transcribes *only* your voice.
- [x] **Phase 2.4 — Always-On `"Hey TARA!"` Wake Word & Persistent `Persona.md`:** Low-CPU `sherpa-onnx` English Zipformer keyword spotter (`voice/wake_word.py`) gated by your local voiceprint to summon TARA and start live dictation hands-free, plus editable `Knowledge/Persona.md` with per-conversation guaranteed identity injection across all adapters.
- [ ] **Phase 3 — `windows-mcp` (Fast OS-Level Desktop Control):** Native URI intents + Windows UIA execution patterns (`InvokePattern`, `ValuePattern`) + tiered safety confirmations + `Ctrl + Alt + Esc` global kill switch.
- [ ] **Phase 4 — Full Conversational Voice Agent:** Low-latency local streaming TTS (`Kokoro-82M`), hands-free auto-send VAD, and natural conversational barge-in.
- [ ] **Phase 5 — Zero-Token Automations & Workflows:** Compile-once declarative YAML workflows triggered by cron, folder watchers, OS events, or voice — running deterministically via local Python/MCPs (0 cloud tokens) with local Ollama for formatting and frontier models only as self-healing fallback.

---

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m pytest servers\mcp-router\tests servers\brain-mcp\tests servers\screen-mcp\tests voice\tests -v
```

---

## License

MIT License — built with care as **Project TARA**.
