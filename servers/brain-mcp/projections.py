"""Derived SQLite projections (facts, conversations, vault docs, and unified FTS5 search)."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from event_store import EventStore

SCHEMA_PROJECTIONS = """
CREATE TABLE IF NOT EXISTS facts (
    fact_id       TEXT PRIMARY KEY,
    entity        TEXT NOT NULL DEFAULT '',
    kind          TEXT NOT NULL DEFAULT 'observation',
    content       TEXT NOT NULL,
    tags_json     TEXT NOT NULL DEFAULT '[]',
    status        TEXT NOT NULL DEFAULT 'active',
    superseded_by TEXT NOT NULL DEFAULT '',
    source        TEXT NOT NULL DEFAULT 'tara',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_facts_status ON facts(status);
CREATE INDEX IF NOT EXISTS idx_facts_entity ON facts(entity);

CREATE TABLE IF NOT EXISTS conversations (
    conversation_id TEXT PRIMARY KEY,
    source          TEXT NOT NULL DEFAULT 'tara-shell',
    title           TEXT NOT NULL DEFAULT '',
    model           TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    turn_count      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_conv_updated ON conversations(updated_at DESC);

CREATE TABLE IF NOT EXISTS chat_messages (
    msg_id           TEXT PRIMARY KEY,
    conversation_id  TEXT NOT NULL,
    ts               TEXT NOT NULL,
    role             TEXT NOT NULL,
    content          TEXT NOT NULL,
    tools_json       TEXT NOT NULL DEFAULT '[]',
    attachments_json TEXT NOT NULL DEFAULT '[]',
    source           TEXT NOT NULL DEFAULT 'tara-shell',
    FOREIGN KEY (conversation_id) REFERENCES conversations(conversation_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON chat_messages(conversation_id, ts);

CREATE TABLE IF NOT EXISTS vault_docs (
    rel_path   TEXT PRIMARY KEY,
    title      TEXT NOT NULL DEFAULT '',
    content    TEXT NOT NULL,
    mtime      REAL NOT NULL DEFAULT 0.0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transcript_cursors (
    file_path  TEXT PRIMARY KEY,
    mtime      REAL NOT NULL DEFAULT 0.0,
    file_size  INTEGER NOT NULL DEFAULT 0,
    last_step  INTEGER NOT NULL DEFAULT -1
);

CREATE VIRTUAL TABLE IF NOT EXISTS brain_fts USING fts5(
    doc_type,
    ref_id,
    title,
    body,
    meta,
    tokenize='porter unicode61'
);
"""


def _sanitize_fts_query(raw: str) -> str:
    """Turn arbitrary natural language into a safe FTS5 query string."""
    tokens = re.findall(r"[A-Za-z0-9_]+", raw.strip())
    if not tokens:
        return ""
    if len(tokens) == 1:
        return f'"{tokens[0]}"*'
    return " OR ".join(f'"{t}"*' for t in tokens[:12])


class ProjectionStore:
    """Manages derived, rebuildable tables + FTS5 search over events, chats, and vault notes."""

    def __init__(self, event_store: EventStore) -> None:
        self.events = event_store
        self._init_schema()

    def _init_schema(self) -> None:
        with self.events.connect() as conn:
            conn.executescript(SCHEMA_PROJECTIONS)

    def clear_projections(self, *, keep_transcript_cursors: bool = False) -> None:
        with self.events.connect() as conn:
            conn.execute("DELETE FROM facts")
            conn.execute("DELETE FROM chat_messages")
            conn.execute("DELETE FROM conversations")
            conn.execute("DELETE FROM vault_docs")
            conn.execute("DELETE FROM brain_fts")
            if not keep_transcript_cursors:
                conn.execute("DELETE FROM transcript_cursors")

    def _upsert_fts(
        self,
        conn: sqlite3.Connection,
        doc_type: str,
        ref_id: str,
        title: str,
        body: str,
        meta: str = "",
    ) -> None:
        conn.execute(
            "DELETE FROM brain_fts WHERE doc_type = ? AND ref_id = ?",
            (doc_type, ref_id),
        )
        conn.execute(
            "INSERT INTO brain_fts (doc_type, ref_id, title, body, meta) VALUES (?, ?, ?, ?, ?)",
            (doc_type, ref_id, title, body, meta),
        )

    def _delete_fts(self, conn: sqlite3.Connection, doc_type: str, ref_id: str) -> None:
        conn.execute(
            "DELETE FROM brain_fts WHERE doc_type = ? AND ref_id = ?",
            (doc_type, ref_id),
        )

    # ── Event Application ─────────────────────────────────────────────────────

    def apply_event(self, evt: dict[str, Any]) -> None:
        etype = evt["event_type"]
        payload = evt["payload"]
        ts = evt["ts"]
        source = evt["source"]
        entity = evt.get("entity", "")

        with self.events.connect() as conn:
            if etype in ("OBSERVATION_ADDED", "FACT_RECORDED", "RULE_ADDED", "CAPTURE_LOGGED"):
                fact_id = payload.get("fact_id") or evt["event_id"]
                kind = payload.get("kind", "observation")
                content = payload.get("content", "")
                tags = payload.get("tags") or []
                conn.execute(
                    """
                    INSERT OR REPLACE INTO facts
                    (fact_id, entity, kind, content, tags_json, status, superseded_by, source, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, 'active', '', ?, ?, ?)
                    """,
                    (fact_id, entity, kind, content, json.dumps(tags), source, ts, ts),
                )
                self._upsert_fts(
                    conn,
                    "memory",
                    fact_id,
                    f"{kind}: {entity}" if entity else kind,
                    content,
                    " ".join(tags) + f" {entity} {kind} {source}",
                )

            elif etype == "FACT_SUPERSEDED":
                old_id = payload.get("old_fact_id", "")
                new_id = payload.get("new_fact_id", "")
                new_content = payload.get("new_content", "")
                tags = payload.get("tags") or []
                kind = payload.get("kind", "fact")
                if old_id:
                    conn.execute(
                        "UPDATE facts SET status='superseded', superseded_by=?, updated_at=? WHERE fact_id=?",
                        (new_id, ts, old_id),
                    )
                    self._delete_fts(conn, "memory", old_id)
                if new_id and new_content:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO facts
                        (fact_id, entity, kind, content, tags_json, status, superseded_by, source, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, 'active', '', ?, ?, ?)
                        """,
                        (new_id, entity, kind, new_content, json.dumps(tags), source, ts, ts),
                    )
                    self._upsert_fts(
                        conn,
                        "memory",
                        new_id,
                        f"{kind}: {entity}" if entity else kind,
                        new_content,
                        " ".join(tags) + f" {entity} {kind} {source}",
                    )

            elif etype == "CHAT_TURN_LOGGED":
                cid = payload.get("conversation_id", "")
                if not cid:
                    return
                title = payload.get("title") or ""
                model = payload.get("model") or ""
                role = payload.get("role", "user")
                content = payload.get("content", "")
                tools = payload.get("tools") or []
                attachments = payload.get("attachments") or []
                msg_id = payload.get("msg_id") or evt["event_id"]

                self._upsert_chat_message(
                    conn,
                    conversation_id=cid,
                    msg_id=msg_id,
                    ts=ts,
                    role=role,
                    content=content,
                    tools=tools,
                    attachments=attachments,
                    source=source,
                    title=title,
                    model=model,
                )

    def _upsert_chat_message(
        self,
        conn: sqlite3.Connection,
        *,
        conversation_id: str,
        msg_id: str,
        ts: str,
        role: str,
        content: str,
        tools: list[str],
        attachments: list[str],
        source: str,
        title: str = "",
        model: str = "",
    ) -> None:
        existing = conn.execute(
            "SELECT title, turn_count FROM conversations WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        if existing is None:
            auto_title = title or (content.strip().splitlines()[0][:72] if content.strip() else conversation_id[:12])
            conn.execute(
                """
                INSERT INTO conversations (conversation_id, source, title, model, created_at, updated_at, turn_count)
                VALUES (?, ?, ?, ?, ?, ?, 1)
                """,
                (conversation_id, source, auto_title, model, ts, ts),
            )
            conv_title = auto_title
        else:
            conv_title = existing["title"] or title
            conn.execute(
                """
                UPDATE conversations
                SET updated_at = ?, model = CASE WHEN ? != '' THEN ? ELSE model END,
                    turn_count = (SELECT COUNT(*) FROM chat_messages WHERE conversation_id = ?) + 1
                WHERE conversation_id = ?
                """,
                (ts, model, model, conversation_id, conversation_id),
            )

        conn.execute(
            """
            INSERT OR REPLACE INTO chat_messages
            (msg_id, conversation_id, ts, role, content, tools_json, attachments_json, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                msg_id,
                conversation_id,
                ts,
                role,
                content,
                json.dumps(tools),
                json.dumps(attachments),
                source,
            ),
        )
        tools_str = " ".join(tools)
        self._upsert_fts(
            conn,
            "chat",
            msg_id,
            f"{conv_title} ({role})",
            content,
            f"{conversation_id} {source} {role} {tools_str}",
        )

    def index_external_chat_messages(
        self,
        conversation_id: str,
        source: str,
        title: str,
        messages: list[dict[str, Any]],
    ) -> int:
        if not messages:
            return 0
        with self.events.connect() as conn:
            for m in messages:
                self._upsert_chat_message(
                    conn,
                    conversation_id=conversation_id,
                    msg_id=m["msg_id"],
                    ts=m["ts"],
                    role=m["role"],
                    content=m["content"],
                    tools=m.get("tools") or [],
                    attachments=m.get("attachments") or [],
                    source=source,
                    title=title,
                )
        return len(messages)

    def upsert_vault_doc(
        self, rel_path: str, title: str, content: str, mtime: float, updated_at: str
    ) -> None:
        with self.events.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO vault_docs (rel_path, title, content, mtime, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (rel_path, title, content, mtime, updated_at),
            )
            self._upsert_fts(conn, "vault", rel_path, title, content, rel_path)

    def remove_missing_vault_docs(self, active_rel_paths: set[str]) -> int:
        removed = 0
        with self.events.connect() as conn:
            rows = conn.execute("SELECT rel_path FROM vault_docs").fetchall()
            for r in rows:
                rp = r["rel_path"]
                if rp not in active_rel_paths:
                    conn.execute("DELETE FROM vault_docs WHERE rel_path = ?", (rp,))
                    self._delete_fts(conn, "vault", rp)
                    removed += 1
        return removed

    def replay_all_events(self) -> int:
        evts = self.events.iter_events(after_seq=0)
        for e in evts:
            self.apply_event(e)
        return len(evts)

    # ── Queries ───────────────────────────────────────────────────────────────

    def get_active_facts(self, kind: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM facts WHERE status = 'active'"
        params: list[Any] = []
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        sql += " ORDER BY entity ASC, updated_at DESC"
        with self.events.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            {
                "fact_id": r["fact_id"],
                "entity": r["entity"],
                "kind": r["kind"],
                "content": r["content"],
                "tags": json.loads(r["tags_json"]),
                "source": r["source"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def get_fact(self, fact_id: str) -> dict[str, Any] | None:
        with self.events.connect() as conn:
            r = conn.execute("SELECT * FROM facts WHERE fact_id = ?", (fact_id,)).fetchone()
        if not r:
            return None
        return {
            "fact_id": r["fact_id"],
            "entity": r["entity"],
            "kind": r["kind"],
            "content": r["content"],
            "tags": json.loads(r["tags_json"]),
            "status": r["status"],
            "source": r["source"],
        }

    def search(self, query: str, scope: str = "all", limit: int = 8) -> list[dict[str, Any]]:
        fts_q = _sanitize_fts_query(query)
        if not fts_q:
            return []
        scope_map = {
            "memories": ("memory",),
            "chats": ("chat",),
            "vault": ("vault",),
            "all": ("memory", "chat", "vault"),
        }
        types = scope_map.get(scope, ("memory", "chat", "vault"))
        placeholders = ",".join("?" for _ in types)
        sql = (
            f"SELECT doc_type, ref_id, title, "
            f"snippet(brain_fts, 3, '[', ']', '…', 24) AS excerpt, meta, bm25(brain_fts) AS rank "
            f"FROM brain_fts "
            f"WHERE brain_fts MATCH ? AND doc_type IN ({placeholders}) "
            f"ORDER BY rank ASC LIMIT ?"
        )
        params: list[Any] = [fts_q, *types, max(1, min(limit, 50))]
        with self.events.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            {
                "type": r["doc_type"],
                "ref_id": r["ref_id"],
                "title": r["title"],
                "excerpt": r["excerpt"],
                "meta": r["meta"],
            }
            for r in rows
        ]

    def search_chats(
        self, query: str, source: str = "all", limit: int = 10
    ) -> list[dict[str, Any]]:
        fts_q = _sanitize_fts_query(query)
        if not fts_q:
            return self.list_recent_conversations(source=source, limit=limit)

        sql = """
            SELECT m.conversation_id, c.title, c.source, c.updated_at, m.role, m.ts, m.tools_json,
                   snippet(brain_fts, 3, '[', ']', '…', 28) AS excerpt,
                   bm25(brain_fts) AS rank
            FROM brain_fts
            JOIN chat_messages m ON m.msg_id = brain_fts.ref_id
            JOIN conversations c ON c.conversation_id = m.conversation_id
            WHERE brain_fts MATCH ? AND brain_fts.doc_type = 'chat'
        """
        params: list[Any] = [fts_q]
        if source and source != "all":
            sql += " AND c.source = ?"
            params.append(source)
        sql += " ORDER BY rank ASC LIMIT ?"
        params.append(max(1, min(limit * 3, 60)))

        with self.events.connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        # Deduplicate by conversation_id keeping best snippet
        seen: set[str] = set()
        results: list[dict[str, Any]] = []
        for r in rows:
            cid = r["conversation_id"]
            if cid in seen:
                continue
            seen.add(cid)
            results.append(
                {
                    "conversation_id": cid,
                    "title": r["title"],
                    "source": r["source"],
                    "updated_at": r["updated_at"],
                    "matched_role": r["role"],
                    "matched_at": r["ts"],
                    "tools": json.loads(r["tools_json"]),
                    "excerpt": r["excerpt"],
                }
            )
            if len(results) >= limit:
                break
        return results

    def list_recent_conversations(
        self, source: str = "all", limit: int = 15
    ) -> list[dict[str, Any]]:
        sql = "SELECT conversation_id, source, title, model, created_at, updated_at, turn_count FROM conversations"
        params: list[Any] = []
        if source and source != "all":
            sql += " WHERE source = ?"
            params.append(source)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(max(1, min(limit, 50)))
        with self.events.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def get_chat_turns(self, conversation_id: str, max_turns: int = 25) -> dict[str, Any]:
        with self.events.connect() as conn:
            conv = conn.execute(
                "SELECT * FROM conversations WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            msgs = conn.execute(
                """
                SELECT msg_id, ts, role, content, tools_json, attachments_json
                FROM chat_messages
                WHERE conversation_id = ?
                ORDER BY ts ASC
                LIMIT ?
                """,
                (conversation_id, max(1, min(max_turns, 100))),
            ).fetchall()
        if not conv:
            return {"found": False, "conversation_id": conversation_id, "turns": []}
        return {
            "found": True,
            "conversation_id": conv["conversation_id"],
            "title": conv["title"],
            "source": conv["source"],
            "model": conv["model"],
            "created_at": conv["created_at"],
            "updated_at": conv["updated_at"],
            "turns": [
                {
                    "ts": m["ts"],
                    "role": m["role"],
                    "content": m["content"],
                    "tools": json.loads(m["tools_json"]),
                    "attachments": json.loads(m["attachments_json"]),
                }
                for m in msgs
            ],
        }
