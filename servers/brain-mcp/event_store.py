"""Append-only SQLite (WAL) event store for Project TARA Brain MCP."""

from __future__ import annotations

import contextlib
import datetime as _dt
import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Iterator


def utc_now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_id(prefix: str = "evt") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


SCHEMA_EVENTS = """
CREATE TABLE IF NOT EXISTS events (
    seq          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id     TEXT    NOT NULL UNIQUE,
    ts           TEXT    NOT NULL,
    source       TEXT    NOT NULL,
    event_type   TEXT    NOT NULL,
    entity       TEXT    NOT NULL DEFAULT '',
    payload_json TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_type   ON events(event_type);
CREATE INDEX IF NOT EXISTS idx_events_entity ON events(entity);
CREATE INDEX IF NOT EXISTS idx_events_ts     ON events(ts);
"""


class EventStore:
    """Immutable append-only event ledger backed by SQLite WAL."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextlib.contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_EVENTS)

    def append(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        source: str = "tara",
        entity: str = "",
        ts: str | None = None,
        event_id: str | None = None,
    ) -> dict[str, Any]:
        eid = event_id or new_id("evt")
        timestamp = ts or utc_now_iso()
        payload_str = json.dumps(payload, ensure_ascii=False)
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO events (event_id, ts, source, event_type, entity, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (eid, timestamp, source, event_type, entity.strip(), payload_str),
            )
            seq = cur.lastrowid
        return {
            "seq": seq,
            "event_id": eid,
            "ts": timestamp,
            "source": source,
            "event_type": event_type,
            "entity": entity.strip(),
            "payload": payload,
        }

    def iter_events(self, after_seq: int = 0) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT seq, event_id, ts, source, event_type, entity, payload_json "
                "FROM events WHERE seq > ? ORDER BY seq ASC",
                (after_seq,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "seq": r["seq"],
                    "event_id": r["event_id"],
                    "ts": r["ts"],
                    "source": r["source"],
                    "event_type": r["event_type"],
                    "entity": r["entity"],
                    "payload": json.loads(r["payload_json"]),
                }
            )
        return out

    def timeline(
        self,
        *,
        date_prefix: str = "",
        entity: str = "",
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if date_prefix:
            clauses.append("ts LIKE ?")
            params.append(f"{date_prefix}%")
        if entity:
            clauses.append("LOWER(entity) = LOWER(?)")
            params.append(entity.strip())

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT seq, event_id, ts, source, event_type, entity, payload_json "
            f"FROM events {where} ORDER BY seq DESC LIMIT ?"
        )
        params.append(max(1, min(limit, 200)))
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            {
                "seq": r["seq"],
                "event_id": r["event_id"],
                "ts": r["ts"],
                "source": r["source"],
                "event_type": r["event_type"],
                "entity": r["entity"],
                "payload": json.loads(r["payload_json"]),
            }
            for r in reversed(rows)
        ]
