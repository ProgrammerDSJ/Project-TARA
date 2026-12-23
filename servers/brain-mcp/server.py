"""Project TARA — Event-Sourced, Folder-Agnostic Brain MCP Server (`tara-brain`)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

# Ensure sibling modules resolve cleanly when launched directly by MCP clients
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:  # mcp 1.x fallback
    from mcp.server.fastmcp import FastMCP as MCPServer

from brain_service import BrainService

mcp = MCPServer(
    "tara-brain",
    instructions=(
        "Project TARA's event-sourced personal memory, vault search, and conversation history layer. "
        "Use brain_search or brain_search_chats to recall past context, user notes, and prior "
        "Antigravity/TARA conversations. Use brain_observe to store durable facts, rules, or observations."
    ),
)

_service: BrainService | None = None


def _brain() -> BrainService:
    global _service
    if _service is None:
        _service = BrainService.from_config()
    return _service


@mcp.tool()
def brain_observe(
    content: str,
    kind: str = "observation",
    entity: str = "",
    tags: list[str] | None = None,
) -> str:
    """Append a new observation, fact, rule, or capture summary to TARA's event-sourced brain.

    Args:
        content: The concise fact, rule, decision, or observation to remember.
        kind: One of 'observation', 'fact', 'rule', or 'capture'.
        entity: Optional topic, project, or person name (e.g. 'TARA', 'Work', 'Study').
        tags: Optional list of short tags (e.g. ['architecture', 'preference']).
    """
    res = _brain().observe(content, kind=kind, entity=entity, tags=tags, source="mcp-agent")
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def brain_update_fact(fact_id: str, new_content: str, reason: str = "") -> str:
    """Supersede an existing fact/rule with updated information while preserving full event history.

    Args:
        fact_id: The ID of the outdated fact (e.g. 'mem_a1b2c3d4e5f6').
        new_content: The updated replacement fact or rule.
        reason: Optional explanation of why it changed.
    """
    res = _brain().update_fact(fact_id, new_content, reason=reason, source="mcp-agent")
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def brain_search(query: str, scope: str = "all", limit: int = 8) -> str:
    """Search across TARA memories, past chats, and all Markdown notes in the user's brain folder.

    Args:
        query: Keywords or topic to search for.
        scope: One of 'all', 'memories', 'chats', or 'vault'.
        limit: Max results to return (default 8).
    """
    hits = _brain().search(query, scope=scope, limit=limit)
    return json.dumps({"query": query, "scope": scope, "results": hits}, ensure_ascii=False, indent=2)


@mcp.tool()
def brain_search_chats(query: str, source: str = "all", limit: int = 10) -> str:
    """Find prior TARA and Antigravity 2.0 conversations about a specific topic.

    Args:
        query: Topic or keywords to search across past conversations (leave blank for most recent).
        source: Filter by 'all', 'tara-shell', or 'antigravity'.
        limit: Max conversations to return (default 10).
    """
    hits = _brain().search_chats(query, source=source, limit=limit)
    return json.dumps({"query": query, "conversations": hits}, ensure_ascii=False, indent=2)


@mcp.tool()
def brain_get_chat(conversation_id: str, max_turns: int = 25) -> str:
    """Retrieve the clean turn-by-turn history of a past TARA or Antigravity conversation.

    Args:
        conversation_id: The conversation ID returned by brain_search_chats.
        max_turns: Maximum number of turns to return (default 25).
    """
    data = _brain().get_chat(conversation_id, max_turns=max_turns)
    return json.dumps(data, ensure_ascii=False, indent=2)


@mcp.tool()
def brain_timeline(date_or_entity: str = "", limit: int = 25) -> str:
    """Inspect chronological history from the append-only event log.

    Args:
        date_or_entity: Either a date prefix ('2026-12-21') or an entity name ('TARA'), or blank for latest.
        limit: Max events to return (default 25).
    """
    evts = _brain().timeline(date_or_entity, limit=limit)
    return json.dumps({"filter": date_or_entity, "events": evts}, ensure_ascii=False, indent=2)


@mcp.tool()
def brain_read(relative_path: str) -> str:
    """Read a Markdown note inside the configured brain folder (vault-agnostic, safe path check).

    Args:
        relative_path: Path relative to brain_root (e.g. 'Notes/Profile.md').
    """
    res = _brain().read_note(relative_path)
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def brain_rebuild_index() -> str:
    """Rebuild all search indexes and Markdown projections cleanly from the append-only event log."""
    res = _brain().rebuild_index()
    return json.dumps(res, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    mcp.run()
