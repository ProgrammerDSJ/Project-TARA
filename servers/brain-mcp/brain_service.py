"""Unified BrainService facade used by both tara-brain MCP server and TARA Shell."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from event_store import EventStore, new_id
from markdown_sync import DEFAULT_PERSONA_MD, MarkdownSync
from projections import ProjectionStore
from transcript_indexer import (
    default_antigravity_brain_dir,
    default_claude_projects_dir,
    default_codex_sessions_dir,
    sync_antigravity_transcripts,
    sync_claude_transcripts,
    sync_codex_transcripts,
)

TARA_HOME = Path.home() / ".tara"
DEFAULT_CONFIG_PATH = TARA_HOME / "config.json"


def load_brain_settings(config_path: Path | None = None) -> dict[str, Any]:
    """Load Brain settings from ~/.tara/config.json (or env overrides)."""
    cfg_file = config_path or Path(os.environ.get("TARA_CONFIG", str(DEFAULT_CONFIG_PATH)))
    defaults: dict[str, Any] = {
        "brain_root": str(Path.home() / "TARA-Brain"),
        "agent_write_subdir": "",
        "db_path": str(TARA_HOME / "brain.db"),
        "antigravity_transcripts_dir": str(default_antigravity_brain_dir()),
        "claude_transcripts_dir": str(default_claude_projects_dir()),
        "codex_transcripts_dir": str(default_codex_sessions_dir()),
        "sync_antigravity_transcripts": True,
        "sync_claude_transcripts": True,
        "sync_codex_transcripts": True,
    }
    if cfg_file.exists():
        try:
            loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                defaults.update({k: v for k, v in loaded.items() if v is not None})
        except Exception:
            pass

    if os.environ.get("TARA_BRAIN_ROOT"):
        defaults["brain_root"] = os.environ["TARA_BRAIN_ROOT"]
    if os.environ.get("TARA_WRITE_SUBDIR") is not None:
        defaults["agent_write_subdir"] = os.environ["TARA_WRITE_SUBDIR"]
    if os.environ.get("TARA_DB_PATH"):
        defaults["db_path"] = os.environ["TARA_DB_PATH"]
    return defaults


def build_fallback_persona_context(
    brain_root: Path | None = None,
    agent_write_subdir: str = "",
) -> str:
    """Zero-DB fallback that ALWAYS returns TARA's persona from Persona.md or built-in default."""
    persona_text = DEFAULT_PERSONA_MD
    if brain_root:
        try:
            md = MarkdownSync(Path(brain_root), agent_write_subdir)
            persona_text = md.read_persona_text()
        except Exception:
            pass
    if persona_text.startswith("---"):
        parts = persona_text.split("---", 2)
        if len(parts) == 3:
            persona_text = parts[2].strip()
    return (
        "<tara_persona>\n"
        "IMPORTANT — Active Persona Override: In this desktop shell session, you ARE TARA.\n"
        "Adopt the persona and identity rules below for every response in this conversation.\n\n"
        f"{persona_text.strip()}\n"
        "</tara_persona>"
    )


class BrainService:
    """High-level operations over the event store, projections, transcripts, and Markdown folder."""

    def __init__(
        self,
        *,
        brain_root: Path,
        db_path: Path,
        agent_write_subdir: str = "",
        antigravity_transcripts_dir: Path | None = None,
        claude_transcripts_dir: Path | None = None,
        codex_transcripts_dir: Path | None = None,
        sync_antigravity: bool = True,
        sync_claude: bool = False,
        sync_codex: bool = False,
    ) -> None:
        self.brain_root = Path(brain_root)
        self.db_path = Path(db_path)
        self.agent_write_subdir = agent_write_subdir
        self.antigravity_transcripts_dir = antigravity_transcripts_dir
        self.claude_transcripts_dir = claude_transcripts_dir
        self.codex_transcripts_dir = codex_transcripts_dir
        self.sync_antigravity = sync_antigravity
        self.sync_claude = sync_claude
        self.sync_codex = sync_codex

        self.events = EventStore(self.db_path)
        self.projections = ProjectionStore(self.events)
        self.md = MarkdownSync(self.brain_root, agent_write_subdir)

    @classmethod
    def from_config(cls, config_path: Path | None = None) -> "BrainService":
        cfg = load_brain_settings(config_path)
        return cls(
            brain_root=Path(cfg["brain_root"]),
            db_path=Path(cfg["db_path"]),
            agent_write_subdir=str(cfg.get("agent_write_subdir") or ""),
            antigravity_transcripts_dir=(
                Path(cfg["antigravity_transcripts_dir"])
                if cfg.get("antigravity_transcripts_dir")
                else None
            ),
            claude_transcripts_dir=(
                Path(cfg["claude_transcripts_dir"])
                if cfg.get("claude_transcripts_dir")
                else None
            ),
            codex_transcripts_dir=(
                Path(cfg["codex_transcripts_dir"])
                if cfg.get("codex_transcripts_dir")
                else None
            ),
            sync_antigravity=bool(cfg.get("sync_antigravity_transcripts", True)),
            sync_claude=bool(cfg.get("sync_claude_transcripts", True)),
            sync_codex=bool(cfg.get("sync_codex_transcripts", True)),
        )

    def sync_sources(self) -> dict[str, Any]:
        """Incrementally sync Markdown files + Antigravity / Claude Code / Codex transcripts."""
        empty = {"conversations_synced": 0, "messages_indexed": 0}
        ag_stats = (
            sync_antigravity_transcripts(
                self.projections, self.antigravity_transcripts_dir, md_sync=self.md
            )
            if self.sync_antigravity
            else dict(empty)
        )
        claude_stats = (
            sync_claude_transcripts(
                self.projections, self.claude_transcripts_dir, md_sync=self.md
            )
            if self.sync_claude
            else dict(empty)
        )
        codex_stats = (
            sync_codex_transcripts(
                self.projections, self.codex_transcripts_dir, md_sync=self.md
            )
            if self.sync_codex
            else dict(empty)
        )
        total_synced = (
            ag_stats["conversations_synced"]
            + claude_stats["conversations_synced"]
            + codex_stats["conversations_synced"]
        )
        if total_synced > 0:
            self.md.rewrite_chats_index(self.projections)
        vault_stats = self.md.scan_vault_into_index(self.projections)
        return {
            "vault": vault_stats,
            "antigravity_transcripts": ag_stats,
            "claude_transcripts": claude_stats,
            "codex_transcripts": codex_stats,
        }

    def build_core_context(self, user_query: str = "") -> str:
        """Build a clean, guaranteed Turn-1 context (Editable Persona.md + Rules + Dormant MCP Catalog).

        Deliberately excludes raw prior chat turns so new sessions start 100% cleanly
        without old-conversation bleed; past chats remain searchable on demand via tara-brain.
        """
        persona_text = self.md.read_persona_text()
        blocks: list[str] = [
            "IMPORTANT — Active Persona Override: You are running inside Project TARA's desktop shell. "
            "Follow the TARA persona below for every turn in this conversation — always identify as TARA, "
            "never as the raw underlying CLI/model engine.",
            persona_text,
            f"Shared Markdown Brain: {self.brain_root} (customizable persona: {self.md.persona_file}).",
        ]

        try:
            rules = self.projections.get_active_facts(kind="rule")
            if rules:
                rule_lines = "\n".join(f"- {r['content']}" for r in rules[:10])
                blocks.append(f"Active User Rules:\n{rule_lines}")
        except Exception:
            pass

        # Include compact 1-line catalog of dormant MCP modules so TARA knows what she can wake via tara-router
        reg_file = TARA_HOME / "mcp_registry.json"
        if reg_file.exists():
            try:
                raw_reg = json.loads(reg_file.read_text(encoding="utf-8-sig"))
                mods = raw_reg.get("modules", raw_reg) if isinstance(raw_reg, dict) else {}
                if mods:
                    mod_lines = "\n".join(
                        f"- {name}: {(cfg.get('description') or '')[:100]}"
                        for name, cfg in sorted(mods.items())
                        if isinstance(cfg, dict)
                    )
                    blocks.append(
                        "Dormant On-Demand MCPs (call tara-router's mcp_inspect_module / mcp_call_module only when needed):\n"
                        + mod_lines
                    )
            except Exception:
                pass

        return "<tara_persona>\n" + "\n\n".join(blocks) + "\n</tara_persona>"

    def observe(
        self,
        content: str,
        *,
        kind: str = "observation",
        entity: str = "",
        tags: list[str] | None = None,
        source: str = "tara",
    ) -> dict[str, Any]:
        kind_norm = kind.strip().lower() if kind else "observation"
        if kind_norm not in ("observation", "fact", "rule", "capture"):
            kind_norm = "observation"

        etype_map = {
            "observation": "OBSERVATION_ADDED",
            "fact": "FACT_RECORDED",
            "rule": "RULE_ADDED",
            "capture": "CAPTURE_LOGGED",
        }
        fact_id = new_id("mem")
        clean_tags = [str(t).strip() for t in (tags or []) if str(t).strip()]

        evt = self.events.append(
            etype_map[kind_norm],
            {
                "fact_id": fact_id,
                "kind": kind_norm,
                "content": content.strip(),
                "tags": clean_tags,
            },
            source=source,
            entity=entity,
        )
        self.projections.apply_event(evt)
        daily_path = self.md.append_daily_entry(
            kind=kind_norm,
            content=content,
            entity=entity,
            tags=clean_tags,
            ts_iso=evt["ts"],
        )
        self.md.rewrite_knowledge_files(self.projections)
        return {
            "fact_id": fact_id,
            "event_id": evt["event_id"],
            "ts": evt["ts"],
            "daily_file": str(daily_path),
        }

    def update_fact(
        self,
        fact_id: str,
        new_content: str,
        *,
        reason: str = "",
        source: str = "tara",
    ) -> dict[str, Any]:
        old = self.projections.get_fact(fact_id)
        if not old:
            raise ValueError(f"Fact '{fact_id}' not found.")

        new_fact_id = new_id("mem")
        evt = self.events.append(
            "FACT_SUPERSEDED",
            {
                "old_fact_id": fact_id,
                "new_fact_id": new_fact_id,
                "old_content": old["content"],
                "new_content": new_content.strip(),
                "kind": old["kind"],
                "tags": old["tags"],
                "reason": reason.strip(),
            },
            source=source,
            entity=old["entity"],
        )
        self.projections.apply_event(evt)
        self.md.append_daily_entry(
            kind="update",
            content=f"Updated `{fact_id}` -> `{new_fact_id}`: {new_content.strip()}"
            + (f" *(reason: {reason.strip()})*" if reason.strip() else ""),
            entity=old["entity"],
            tags=["update"],
            ts_iso=evt["ts"],
        )
        self.md.rewrite_knowledge_files(self.projections)
        return {
            "old_fact_id": fact_id,
            "new_fact_id": new_fact_id,
            "event_id": evt["event_id"],
        }

    def log_chat_turn(
        self,
        *,
        conversation_id: str,
        role: str,
        content: str,
        title: str = "",
        model: str = "",
        tools: list[str] | None = None,
        attachments: list[str] | None = None,
        source: str = "tara-shell",
    ) -> dict[str, Any]:
        msg_id = new_id("msg")
        evt = self.events.append(
            "CHAT_TURN_LOGGED",
            {
                "conversation_id": conversation_id,
                "msg_id": msg_id,
                "title": title,
                "model": model,
                "role": role,
                "content": content,
                "tools": tools or [],
                "attachments": attachments or [],
            },
            source=source,
            entity=title[:40] if title else "TARA",
        )
        self.projections.apply_event(evt)
        chat_file = self.md.append_chat_turn_md(
            conversation_id=conversation_id,
            title=title,
            role=role,
            content=content,
            model=model,
            tools=tools,
            attachments=attachments,
        )
        self.md.rewrite_chats_index(self.projections)
        return {"msg_id": msg_id, "event_id": evt["event_id"], "chat_file": str(chat_file)}

    def search(self, query: str, *, scope: str = "all", limit: int = 8) -> list[dict[str, Any]]:
        self.sync_sources()
        return self.projections.search(query, scope=scope, limit=limit)

    def search_chats(
        self, query: str, *, source: str = "all", limit: int = 10
    ) -> list[dict[str, Any]]:
        self.sync_sources()
        return self.projections.search_chats(query, source=source, limit=limit)

    def get_chat(self, conversation_id: str, *, max_turns: int = 25) -> dict[str, Any]:
        self.sync_sources()
        return self.projections.get_chat_turns(conversation_id, max_turns=max_turns)

    def list_recent_chats(self, *, source: str = "all", limit: int = 20) -> list[dict[str, Any]]:
        return self.projections.list_recent_conversations(source=source, limit=limit)

    def timeline(self, date_or_entity: str = "", *, limit: int = 25) -> list[dict[str, Any]]:
        val = date_or_entity.strip()
        if len(val) >= 7 and val[:4].isdigit() and val[4] == "-":
            return self.events.timeline(date_prefix=val, limit=limit)
        return self.events.timeline(entity=val, limit=limit)

    def read_note(self, relative_path: str) -> dict[str, Any]:
        target = self.md.resolve_safe_note(relative_path)
        if not target.is_file():
            raise FileNotFoundError(f"Note not found: {relative_path}")
        return {
            "relative_path": target.relative_to(self.md.brain_root).as_posix(),
            "content": target.read_text(encoding="utf-8", errors="replace"),
        }

    def rebuild_index(self) -> dict[str, Any]:
        """Wipe derived tables and rebuild 100% from append-only events + brain_root + transcripts."""
        self.projections.clear_projections(keep_transcript_cursors=False)
        replayed = self.projections.replay_all_events()
        self.md.rewrite_knowledge_files(self.projections)
        sync_stats = self.sync_sources()
        self.md.rewrite_chats_index(self.projections)
        return {
            "events_replayed": replayed,
            **sync_stats,
        }
