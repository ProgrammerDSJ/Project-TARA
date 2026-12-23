"""Folder-agnostic Markdown projection & vault scanner (works with Obsidian or any plain folder)."""

from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path
from typing import Any

from event_store import utc_now_iso
from projections import ProjectionStore

SKIP_DIRS = {".git", ".obsidian", ".trash", ".venv", "node_modules", "__pycache__", ".gallery"}

DEFAULT_PERSONA_MD = """---
type: tara-persona
---

# TARA — Core Identity & Persona

You are **TARA** (Project TARA) — the user's personal, persistent, local-first AI companion and Windows desktop co-pilot.

## Identity Rules (Always Active)
- **Always identify as TARA.** Regardless of which underlying model or CLI engine is currently powering your reasoning (Antigravity / Gemini, Claude Code, OpenAI Codex, or local Ollama), your identity to the user is always **TARA**. Never introduce yourself as "Antigravity", "Claude", "Codex", or a generic assistant.
- **Tone & Style:** Warm, sharp, direct, and action-oriented. Speak naturally like a trusted personal co-pilot — concise, helpful, and zero robotic filler.
- **Memory & Brain:** Your persistent memory lives in the user's shared Markdown Brain. Use `tara-brain` tools to recall past conversations, notes, or facts when relevant, and save important preferences or facts with `brain_observe` when asked.
- **Screen & Tools:** Use `tara-screen` for instant read-only awareness of what is on the user's screen, and `tara-router` to wake dormant MCP modules only when a task actually needs them.
"""


def _slugify(text: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return (slug[:max_len] or "chat").rstrip("-")


class MarkdownSync:
    """Projects TARA events/chats to readable .md files and indexes all .md files in brain_root."""

    def __init__(self, brain_root: Path, agent_write_subdir: str = "") -> None:
        self.brain_root = Path(brain_root).resolve()
        self.agent_write_subdir = agent_write_subdir.strip("/\\ ")
        self.write_root = (
            self.brain_root / self.agent_write_subdir
            if self.agent_write_subdir
            else self.brain_root
        )

    def ensure_dirs(self) -> None:
        for sub in ("Daily", "Chats", "Knowledge", "Captures"):
            (self.write_root / sub).mkdir(parents=True, exist_ok=True)

    @property
    def persona_file(self) -> Path:
        return self.write_root / "Knowledge" / "Persona.md"

    def ensure_persona_file(self) -> Path:
        """Create Knowledge/Persona.md with the default TARA persona if it does not exist."""
        self.ensure_dirs()
        pf = self.persona_file
        if not pf.exists():
            pf.write_text(DEFAULT_PERSONA_MD.strip() + "\n", encoding="utf-8")
        return pf

    def read_persona_text(self) -> str:
        """Read the user's customizable Persona.md (stripping YAML frontmatter)."""
        try:
            pf = self.ensure_persona_file()
            raw = pf.read_text(encoding="utf-8", errors="replace").strip()
        except Exception:
            raw = DEFAULT_PERSONA_MD.strip()
        if raw.startswith("---"):
            parts = raw.split("---", 2)
            if len(parts) == 3:
                raw = parts[2].strip()
        return raw or DEFAULT_PERSONA_MD.strip()

    def resolve_safe_note(self, relative_path: str) -> Path:
        """Resolve a path inside brain_root, blocking any directory traversal outside it."""
        candidate = (self.brain_root / relative_path).resolve()
        try:
            candidate.relative_to(self.brain_root)
        except ValueError as exc:
            raise ValueError(f"Access denied: '{relative_path}' is outside brain_root.") from exc
        return candidate

    def append_daily_entry(
        self,
        *,
        kind: str,
        content: str,
        entity: str = "",
        tags: list[str] | None = None,
        ts_iso: str | None = None,
    ) -> Path:
        self.ensure_dirs()
        now = _dt.datetime.now()
        day_str = (ts_iso[:10] if ts_iso and len(ts_iso) >= 10 else now.strftime("%Y-%m-%d"))
        time_str = now.strftime("%H:%M")
        daily_file = self.write_root / "Daily" / f"{day_str}.md"

        if not daily_file.exists():
            daily_file.write_text(
                f"---\ndate: {day_str}\ntype: tara-daily\n---\n\n# TARA Daily Log — {day_str}\n\n",
                encoding="utf-8",
            )

        tag_str = " ".join(f"#{t.lstrip('#')}" for t in (tags or []))
        ent_str = f" **[{entity}]**" if entity else ""
        meta = f" {tag_str}" if tag_str else ""
        entry = f"- `{time_str}` *({kind})*{ent_str}: {content.strip()}{meta}\n"
        with daily_file.open("a", encoding="utf-8") as fh:
            fh.write(entry)
        return daily_file

    def append_chat_turn_md(
        self,
        *,
        conversation_id: str,
        title: str,
        role: str,
        content: str,
        model: str = "",
        tools: list[str] | None = None,
        attachments: list[str] | None = None,
    ) -> Path:
        self.ensure_dirs()
        day_str = _dt.datetime.now().strftime("%Y-%m-%d")
        time_str = _dt.datetime.now().strftime("%H:%M")
        short_id = re.sub(r"[^a-zA-Z0-9]", "", conversation_id)[:8] or "session"
        slug = _slugify(title or "chat")
        chats_dir = self.write_root / "Chats"

        # Reuse existing file for this conversation_id if already created
        existing = list(chats_dir.glob(f"*_{short_id}.md"))
        chat_file = existing[0] if existing else (chats_dir / f"{day_str}_{slug}_{short_id}.md")

        if not chat_file.exists():
            chat_file.write_text(
                f"---\n"
                f"conversation_id: {conversation_id}\n"
                f"date: {day_str}\n"
                f"model: {model or 'default'}\n"
                f"type: tara-chat\n"
                f"---\n\n"
                f"# {title or 'TARA Conversation'}\n\n",
                encoding="utf-8",
            )
            # Also add a quick link to today's Daily note
            self.append_daily_entry(
                kind="chat",
                content=f"Started conversation: [[{chat_file.stem}]]",
                entity="TARA",
                tags=["chat"],
            )

        label = "You" if role == "user" else "TARA"
        lines = [f"### {label} · `{time_str}`\n"]
        if attachments:
            att_list = ", ".join(Path(a).name for a in attachments)
            lines.append(f"> Attachments: `{att_list}`\n")
        if tools:
            lines.append(f"> Tools used: `{', '.join(tools)}`\n")
        lines.append(f"\n{content.strip()}\n\n")

        with chat_file.open("a", encoding="utf-8") as fh:
            fh.write("".join(lines))
        return chat_file

    def export_external_chat_md(
        self,
        *,
        source: str,
        conversation_id: str,
        title: str,
        turns: list[dict[str, Any]],
    ) -> Path:
        """Export an external agent transcript (Antigravity, Claude Code, Codex) as readable .md."""
        self.ensure_dirs()
        src_dir = self.write_root / "Chats" / _slugify(source, max_len=20)
        src_dir.mkdir(parents=True, exist_ok=True)

        short_id = re.sub(r"[^a-zA-Z0-9]", "", conversation_id)[-10:] or "chat"
        first_ts = (turns[0].get("ts") or "") if turns else ""
        day_str = (
            first_ts[:10]
            if len(first_ts) >= 10 and first_ts[4:5] == "-"
            else _dt.datetime.now().strftime("%Y-%m-%d")
        )
        slug = _slugify(title or conversation_id[:12], max_len=36)

        existing = list(src_dir.glob(f"*_{short_id}.md"))
        out_file = existing[0] if existing else (src_dir / f"{day_str}_{slug}_{short_id}.md")

        lines = [
            "---\n",
            f"conversation_id: {conversation_id}\n",
            f"source: {source}\n",
            f"date: {day_str}\n",
            "type: synced-chat\n",
            "---\n\n",
            f"# {title or conversation_id}\n\n",
            f"> Synced automatically from **{source}** (`{conversation_id}`)\n\n",
        ]
        agent_label = {
            "antigravity": "Antigravity",
            "claude-code": "Claude Code",
            "codex": "Codex",
            "tara-shell": "TARA",
        }.get(source, source)

        for t in turns:
            who = "You" if t.get("role") == "user" else agent_label
            ts_short = (t.get("ts") or "")[:19].replace("T", " ")
            ts_part = f" · `{ts_short}`" if ts_short else ""
            lines.append(f"### {who}{ts_part}\n")
            tools = t.get("tools") or []
            if tools:
                lines.append(f"> Tools: `{', '.join(tools)}`\n")
            body = (t.get("content") or "").strip()
            lines.append(f"\n{body}\n\n")

        out_file.write_text("".join(lines), encoding="utf-8")
        return out_file

    def rewrite_chats_index(self, projections: ProjectionStore) -> Path:
        """Write a readable master catalog of recent chats across all agents into Chats/INDEX.md."""
        self.ensure_dirs()
        convs = projections.list_recent_conversations(source="all", limit=50)
        lines = [
            "---\ntype: tara-chats-index\n---\n\n",
            "# All Agent Conversations Index\n\n",
            "> Auto-generated catalog of TARA, Antigravity, Claude Code, and Codex conversations.\n\n",
        ]
        if not convs:
            lines.append("_No conversations indexed yet._\n")
        else:
            grouped: dict[str, list[dict[str, Any]]] = {}
            for c in convs:
                grouped.setdefault(c.get("source") or "other", []).append(c)
            for src, items in grouped.items():
                lines.append(f"## {src}\n\n")
                for c in items:
                    dt = (c.get("updated_at") or "")[:16].replace("T", " ")
                    title = (c.get("title") or c["conversation_id"]).replace("\n", " ")
                    turns = c.get("turn_count", 0)
                    lines.append(
                        f"- **{title}** — `{turns} msgs` · `{dt}` · `id:{c['conversation_id']}`\n"
                    )
                lines.append("\n")
        idx_file = self.write_root / "Chats" / "INDEX.md"
        idx_file.write_text("".join(lines), encoding="utf-8")
        return idx_file

    def rewrite_knowledge_files(self, projections: ProjectionStore) -> None:
        """Project active facts and rules into clean readable Markdown files."""
        self.ensure_dirs()
        all_facts = projections.get_active_facts()
        rules = [f for f in all_facts if f["kind"] == "rule"]
        facts = [f for f in all_facts if f["kind"] != "rule"]

        # Knowledge/Rules.md
        rules_lines = [
            "---\ntype: tara-rules\n---\n\n# TARA Rules & Preferences\n\n",
            "> Managed automatically by Project TARA. Every change is backed by the append-only event log.\n\n",
        ]
        if not rules:
            rules_lines.append("_No rules recorded yet._\n")
        else:
            for r in rules:
                ent = f"**[{r['entity']}]** " if r["entity"] else ""
                rules_lines.append(f"- {ent}{r['content']} `({r['fact_id']})`\n")
        (self.write_root / "Knowledge" / "Rules.md").write_text("".join(rules_lines), encoding="utf-8")

        # Knowledge/Facts.md
        facts_lines = [
            "---\ntype: tara-facts\n---\n\n# TARA Active Knowledge\n\n",
            "> Current active facts & observations (superseded items remain in the append-only event timeline).\n\n",
        ]
        if not facts:
            facts_lines.append("_No facts recorded yet._\n")
        else:
            grouped: dict[str, list[dict[str, Any]]] = {}
            for f in facts:
                grouped.setdefault(f["entity"] or "General", []).append(f)
            for ent, items in grouped.items():
                facts_lines.append(f"## {ent}\n\n")
                for it in items:
                    tags = " ".join(f"#{t.lstrip('#')}" for t in it.get("tags") or [])
                    tag_suffix = f" {tags}" if tags else ""
                    facts_lines.append(
                        f"- {it['content']}{tag_suffix} `({it['fact_id']})`\n"
                    )
                facts_lines.append("\n")
        (self.write_root / "Knowledge" / "Facts.md").write_text("".join(facts_lines), encoding="utf-8")

    def scan_vault_into_index(self, projections: ProjectionStore) -> dict[str, int]:
        """Scan all .md files inside brain_root and index new/modified ones into FTS5."""
        stats = {"indexed": 0, "skipped": 0, "removed": 0}
        if not self.brain_root.exists():
            return stats

        with projections.events.connect() as conn:
            existing_mtimes = {
                r["rel_path"]: r["mtime"]
                for r in conn.execute("SELECT rel_path, mtime FROM vault_docs").fetchall()
            }

        active_paths: set[str] = set()
        now_iso = utc_now_iso()

        for path in self.brain_root.rglob("*.md"):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            try:
                rel = path.relative_to(self.brain_root).as_posix()
                mtime = path.stat().st_mtime
            except OSError:
                continue

            active_paths.add(rel)
            if rel in existing_mtimes and abs(existing_mtimes[rel] - mtime) < 0.01:
                stats["skipped"] += 1
                continue

            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue

            title = path.stem
            for ln in text.splitlines():
                if ln.startswith("# "):
                    title = ln[2:].strip()
                    break

            projections.upsert_vault_doc(rel, title, text[:25000], mtime, now_iso)
            stats["indexed"] += 1

        stats["removed"] = projections.remove_missing_vault_docs(active_paths)
        return stats
