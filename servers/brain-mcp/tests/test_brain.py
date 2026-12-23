"""Automated tests for Project TARA Brain MCP (uses isolated temp directories only)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

_BRAIN_DIR = Path(__file__).resolve().parents[1]
if str(_BRAIN_DIR) not in sys.path:
    sys.path.insert(0, str(_BRAIN_DIR))

from brain_service import BrainService


def _make_service(tmp_path: Path) -> tuple[BrainService, Path, Path]:
    brain_root = tmp_path / "PlainBrainFolder"
    brain_root.mkdir()
    # Add a user-authored note (works with or without Obsidian!)
    (brain_root / "AboutMe.md").write_text(
        "# About User\n\nBuilding Project TARA as an open-source desktop AI assistant.\n",
        encoding="utf-8",
    )
    ag_dir = tmp_path / "ag_transcripts"
    ag_dir.mkdir()
    claude_dir = tmp_path / "claude_projects"
    claude_dir.mkdir()
    codex_dir = tmp_path / "codex_sessions"
    codex_dir.mkdir()
    svc = BrainService(
        brain_root=brain_root,
        db_path=tmp_path / "brain.db",
        agent_write_subdir="TARA",
        antigravity_transcripts_dir=ag_dir,
        claude_transcripts_dir=claude_dir,
        codex_transcripts_dir=codex_dir,
        sync_antigravity=True,
        sync_claude=True,
        sync_codex=True,
    )
    return svc, brain_root, ag_dir


def test_observe_and_markdown_projection(tmp_path: Path) -> None:
    svc, brain_root, _ = _make_service(tmp_path)
    res = svc.observe(
        "Always use dark minimalist UI for TARA",
        kind="rule",
        entity="TARA",
        tags=["ui", "design"],
    )
    assert res["fact_id"].startswith("mem_")
    assert Path(res["daily_file"]).exists()

    rules_md = (brain_root / "TARA" / "Knowledge" / "Rules.md").read_text(encoding="utf-8")
    assert "dark minimalist UI" in rules_md

    hits = svc.search("minimalist", scope="memories")
    assert len(hits) == 1
    assert hits[0]["ref_id"] == res["fact_id"]


def test_supersede_preserves_event_history(tmp_path: Path) -> None:
    svc, _, _ = _make_service(tmp_path)
    old = svc.observe("Project is named AntigravityCopilot", kind="fact", entity="TARA")
    upd = svc.update_fact(old["fact_id"], "Project is named TARA", reason="Dedicated rename")

    # Old fact should no longer appear in active search
    old_hits = svc.search("AntigravityCopilot", scope="memories")
    assert all(h["ref_id"] != old["fact_id"] for h in old_hits)

    # New fact should appear
    new_hits = svc.search("named TARA", scope="memories")
    assert any(h["ref_id"] == upd["new_fact_id"] for h in new_hits)

    # Timeline preserves both original and superseded events
    tl = svc.timeline("TARA")
    types = [e["event_type"] for e in tl]
    assert "FACT_RECORDED" in types and "FACT_SUPERSEDED" in types


def test_chat_logging_and_antigravity_transcript_ingestion(tmp_path: Path) -> None:
    svc, brain_root, ag_dir = _make_service(tmp_path)

    # 1. Log a TARA widget chat turn
    svc.log_chat_turn(
        conversation_id="conv-tara-1",
        role="user",
        content="How do we configure Spotify automation?",
        title="Spotify Automation",
        model="gemini-4-neon-medium",
    )
    svc.log_chat_turn(
        conversation_id="conv-tara-1",
        role="assistant",
        content="We will use Windows UIA and spotify:search URI intents.",
        title="Spotify Automation",
        tools=["brain_search", "win_launch_app"],
    )

    # Verify readable Markdown chat log + INDEX.md were created
    chat_files = [f for f in (brain_root / "TARA" / "Chats").glob("*.md") if f.name != "INDEX.md"]
    assert len(chat_files) == 1
    assert "spotify:search" in chat_files[0].read_text(encoding="utf-8")

    # 2. Simulate an Antigravity 2.0 transcript.jsonl on disk
    log_path = ag_dir / "ag-conv-99" / ".system_generated" / "logs" / "transcript.jsonl"
    log_path.parent.mkdir(parents=True)
    lines = [
        json.dumps(
            {
                "step_index": 0,
                "type": "USER_INPUT",
                "created_at": "2026-12-20T10:00:00Z",
                "content": "Help me design the Ollama offline fallback for TARA.",
            }
        ),
        json.dumps(
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "created_at": "2026-12-20T10:00:05Z",
                "content": "Connect to localhost:11434/api/chat with streaming.",
                "tool_calls": [{"name": "read_file"}],
            }
        ),
    ]
    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # 3. Search across BOTH TARA and Antigravity conversations
    spotify_chats = svc.search_chats("Spotify")
    assert any(c["conversation_id"] == "conv-tara-1" for c in spotify_chats)

    ollama_chats = svc.search_chats("Ollama offline")
    assert any(c["conversation_id"] == "ag-conv-99" and c["source"] == "antigravity" for c in ollama_chats)

    # Verify Antigravity chat was ALSO exported as readable Markdown + INDEX.md
    ag_md_files = list((brain_root / "TARA" / "Chats" / "antigravity").glob("*.md"))
    assert len(ag_md_files) == 1
    assert (brain_root / "TARA" / "Chats" / "INDEX.md").exists()

    # Verify Turn-1 core context has editable Persona.md + active rules (and does NOT bleed raw old chats!)
    svc.observe("Always reply concisely", kind="rule", entity="TARA")
    ctx = svc.build_core_context("Ollama")
    assert "<tara_persona>" in ctx and "Always reply concisely" in ctx
    assert "Always identify as TARA" in ctx
    assert (brain_root / "TARA" / "Knowledge" / "Persona.md").exists()
    assert "localhost:11434" not in ctx

    # Verify custom Persona.md edits are picked up by both BrainService and zero-DB fallback
    from brain_service import build_fallback_persona_context

    (brain_root / "TARA" / "Knowledge" / "Persona.md").write_text(
        "# Custom TARA\nSpeak like a calm mission-control co-pilot.\n", encoding="utf-8"
    )
    assert "mission-control co-pilot" in svc.build_core_context()
    assert "mission-control co-pilot" in build_fallback_persona_context(brain_root, "TARA")

    # 4. Pull full turn history
    turns = svc.get_chat("ag-conv-99")
    assert turns["found"] is True
    assert len(turns["turns"]) == 2
    assert "read_file" in turns["turns"][1]["tools"]


def test_rebuild_index_from_events_and_path_safety(tmp_path: Path) -> None:
    svc, _, _ = _make_service(tmp_path)
    svc.observe("Voice agent will use Silero VAD and Kokoro TTS", kind="fact", entity="Voice")
    stats = svc.rebuild_index()
    assert stats["events_replayed"] == 1
    assert stats["vault"]["indexed"] >= 1

    # Both vault note and replayed event are searchable after full wipe + rebuild
    assert len(svc.search("Silero", scope="memories")) == 1
    assert len(svc.search("open-source", scope="vault")) >= 1

    # Path traversal must be blocked
    try:
        svc.read_note("../outside_secret.md")
        raise AssertionError("Expected ValueError for path traversal")
    except ValueError:
        pass
