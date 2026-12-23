"""Multi-agent conversation transcript ingestor (Antigravity, Claude Code, OpenAI Codex)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from markdown_sync import MarkdownSync
from projections import ProjectionStore


def default_antigravity_brain_dir() -> Path:
    return Path.home() / ".gemini" / "antigravity" / "brain"


def default_claude_projects_dir() -> Path:
    return Path.home() / ".claude" / "projects"


def default_codex_sessions_dir() -> Path:
    return Path.home() / ".codex" / "sessions"


def _cursor_map(projections: ProjectionStore) -> dict[str, tuple[float, int, int]]:
    with projections.events.connect() as conn:
        return {
            r["file_path"]: (r["mtime"], r["file_size"], r["last_step"])
            for r in conn.execute(
                "SELECT file_path, mtime, file_size, last_step FROM transcript_cursors"
            ).fetchall()
        }


def _save_cursor(
    projections: ProjectionStore, key: str, mtime: float, size: int, last_step: int
) -> None:
    with projections.events.connect() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO transcript_cursors (file_path, mtime, file_size, last_step)
            VALUES (?, ?, ?, ?)
            """,
            (key, mtime, size, last_step),
        )


def _clean_user_text(raw: str) -> str:
    """Strip wrapper tags like <USER_REQUEST> if present so titles & transcripts read cleanly."""
    m = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", raw, re.DOTALL)
    text = m.group(1) if m else raw
    return text.strip()


# ── 1. Antigravity 2.0 (transcript.jsonl) ─────────────────────────────────────

def sync_antigravity_transcripts(
    projections: ProjectionStore,
    antigravity_brain_dir: Path | None = None,
    md_sync: MarkdownSync | None = None,
) -> dict[str, int]:
    root = antigravity_brain_dir or default_antigravity_brain_dir()
    stats = {"conversations_synced": 0, "messages_indexed": 0}
    if not root.exists():
        return stats

    cursors = _cursor_map(projections)

    for conv_dir in root.iterdir():
        if not conv_dir.is_dir():
            continue
        log_file = conv_dir / ".system_generated" / "logs" / "transcript.jsonl"
        if not log_file.is_file():
            continue

        st = log_file.stat()
        key = str(log_file)
        prev = cursors.get(key)
        if prev and abs(prev[0] - st.st_mtime) < 0.01 and prev[1] == st.st_size:
            continue

        last_step = prev[2] if prev else -1
        conv_id = conv_dir.name
        new_msgs: list[dict[str, Any]] = []
        title = ""
        max_step = last_step

        try:
            with log_file.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    step_idx = int(obj.get("step_index", 0) or 0)
                    step_type = obj.get("type", "")
                    content = _clean_user_text(obj.get("content") or "")

                    if step_type == "USER_INPUT" and not title and content:
                        title = content.splitlines()[0][:72]

                    if step_idx <= last_step:
                        continue
                    if step_idx > max_step:
                        max_step = step_idx

                    if step_type == "USER_INPUT" and content:
                        new_msgs.append(
                            {
                                "msg_id": f"agy_{conv_id}_{step_idx}",
                                "ts": obj.get("created_at") or "",
                                "role": "user",
                                "content": content[:4000],
                                "tools": [],
                            }
                        )
                    elif step_type == "PLANNER_RESPONSE":
                        tool_calls = obj.get("tool_calls") or []
                        tool_names: list[str] = []
                        if isinstance(tool_calls, list):
                            for tc in tool_calls:
                                if isinstance(tc, dict):
                                    tname = tc.get("name") or tc.get("tool_name")
                                    if tname:
                                        tool_names.append(str(tname))
                        if content or tool_names:
                            body = content[:4000] if content else f"(Ran tools: {', '.join(tool_names)})"
                            new_msgs.append(
                                {
                                    "msg_id": f"agy_{conv_id}_{step_idx}",
                                    "ts": obj.get("created_at") or "",
                                    "role": "assistant",
                                    "content": body,
                                    "tools": tool_names,
                                }
                            )
        except OSError:
            continue

        if new_msgs:
            clean_title = title or conv_id[:12]
            count = projections.index_external_chat_messages(
                conversation_id=conv_id,
                source="antigravity",
                title=clean_title,
                messages=new_msgs,
            )
            if md_sync is not None:
                full_chat = projections.get_chat_turns(conv_id, max_turns=200)
                md_sync.export_external_chat_md(
                    source="antigravity",
                    conversation_id=conv_id,
                    title=clean_title,
                    turns=full_chat.get("turns") or new_msgs,
                )
            stats["conversations_synced"] += 1
            stats["messages_indexed"] += count

        _save_cursor(projections, key, st.st_mtime, st.st_size, max_step)

    return stats


# ── 2. Claude Code (~/.claude/projects/**/*.jsonl) ────────────────────────────

def _extract_claude_content(msg: dict[str, Any]) -> tuple[str, list[str]]:
    raw_content = msg.get("content")
    if isinstance(raw_content, str):
        return raw_content.strip(), []
    texts: list[str] = []
    tools: list[str] = []
    if isinstance(raw_content, list):
        for part in raw_content:
            if not isinstance(part, dict):
                continue
            ptype = part.get("type")
            if ptype == "text" and part.get("text"):
                texts.append(str(part["text"]).strip())
            elif ptype == "tool_use" and part.get("name"):
                tools.append(str(part["name"]))
    return "\n".join(t for t in texts if t), tools


def sync_claude_transcripts(
    projections: ProjectionStore,
    claude_projects_dir: Path | None = None,
    md_sync: MarkdownSync | None = None,
) -> dict[str, int]:
    root = claude_projects_dir or default_claude_projects_dir()
    stats = {"conversations_synced": 0, "messages_indexed": 0}
    if not root.exists():
        return stats

    cursors = _cursor_map(projections)

    for log_file in root.rglob("*.jsonl"):
        st = log_file.stat()
        key = str(log_file)
        prev = cursors.get(key)
        if prev and abs(prev[0] - st.st_mtime) < 0.01 and prev[1] == st.st_size:
            continue

        last_line = prev[2] if prev else -1
        conv_id = f"claude_{log_file.stem}"
        new_msgs: list[dict[str, Any]] = []
        title = ""
        max_line = last_line

        try:
            with log_file.open("r", encoding="utf-8", errors="replace") as fh:
                for idx, line in enumerate(fh):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    otype = obj.get("type")
                    if otype not in ("user", "assistant"):
                        continue
                    msg = obj.get("message")
                    if not isinstance(msg, dict):
                        continue
                    text, tools = _extract_claude_content(msg)
                    if otype == "user" and not title and text:
                        title = text.splitlines()[0][:72]

                    if idx <= last_line:
                        continue
                    max_line = idx

                    if text or tools:
                        body = text[:4000] if text else f"(Ran tools: {', '.join(tools)})"
                        new_msgs.append(
                            {
                                "msg_id": f"{conv_id}_{idx}",
                                "ts": obj.get("timestamp") or "",
                                "role": "user" if otype == "user" else "assistant",
                                "content": body,
                                "tools": tools,
                            }
                        )
        except OSError:
            continue

        if new_msgs:
            clean_title = title or log_file.stem[:14]
            count = projections.index_external_chat_messages(
                conversation_id=conv_id,
                source="claude-code",
                title=clean_title,
                messages=new_msgs,
            )
            if md_sync is not None:
                full_chat = projections.get_chat_turns(conv_id, max_turns=200)
                md_sync.export_external_chat_md(
                    source="claude-code",
                    conversation_id=conv_id,
                    title=clean_title,
                    turns=full_chat.get("turns") or new_msgs,
                )
            stats["conversations_synced"] += 1
            stats["messages_indexed"] += count

        _save_cursor(projections, key, st.st_mtime, st.st_size, max(max_line, 0))

    return stats


# ── 3. OpenAI Codex (~/.codex/sessions/**/*.jsonl) ────────────────────────────

def _extract_codex_text(payload: dict[str, Any]) -> str:
    content = payload.get("content")
    if isinstance(content, str):
        return content.strip()
    texts: list[str] = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict):
                txt = item.get("text") or item.get("input_text") or item.get("output_text")
                if txt:
                    texts.append(str(txt).strip())
    return "\n".join(t for t in texts if t)


def sync_codex_transcripts(
    projections: ProjectionStore,
    codex_sessions_dir: Path | None = None,
    md_sync: MarkdownSync | None = None,
) -> dict[str, int]:
    root = codex_sessions_dir or default_codex_sessions_dir()
    stats = {"conversations_synced": 0, "messages_indexed": 0}
    if not root.exists():
        return stats

    cursors = _cursor_map(projections)

    for log_file in root.rglob("*.jsonl"):
        st = log_file.stat()
        key = str(log_file)
        prev = cursors.get(key)
        if prev and abs(prev[0] - st.st_mtime) < 0.01 and prev[1] == st.st_size:
            continue

        last_line = prev[2] if prev else -1
        conv_id = f"codex_{log_file.stem[-16:]}"
        new_msgs: list[dict[str, Any]] = []
        title = ""
        max_line = last_line

        try:
            with log_file.open("r", encoding="utf-8", errors="replace") as fh:
                for idx, line in enumerate(fh):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    if obj.get("type") != "response_item":
                        continue
                    payload = obj.get("payload")
                    if not isinstance(payload, dict):
                        continue
                    ptype = payload.get("type")
                    role = payload.get("role")

                    if ptype == "message" and role in ("user", "assistant"):
                        text = _extract_codex_text(payload)
                        if not text or text.startswith("<environment_context>"):
                            continue
                        if role == "user" and not title:
                            title = text.splitlines()[0][:72]
                        if idx <= last_line:
                            continue
                        max_line = idx
                        new_msgs.append(
                            {
                                "msg_id": f"{conv_id}_{idx}",
                                "ts": obj.get("timestamp") or "",
                                "role": role,
                                "content": text[:4000],
                                "tools": [],
                            }
                        )
        except OSError:
            continue

        if new_msgs:
            clean_title = title or log_file.stem[-14:]
            count = projections.index_external_chat_messages(
                conversation_id=conv_id,
                source="codex",
                title=clean_title,
                messages=new_msgs,
            )
            if md_sync is not None:
                full_chat = projections.get_chat_turns(conv_id, max_turns=200)
                md_sync.export_external_chat_md(
                    source="codex",
                    conversation_id=conv_id,
                    title=clean_title,
                    turns=full_chat.get("turns") or new_msgs,
                )
            stats["conversations_synced"] += 1
            stats["messages_indexed"] += count

        _save_cursor(projections, key, st.st_mtime, st.st_size, max(max_line, 0))

    return stats
