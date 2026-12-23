"""Lazy on-demand MCP Router Server (`tara-router`) — keeps heavy MCPs dormant until needed."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer

from registry import load_registry


class _StdioMcpClient:
    """Deadlock-free, Windows-native JSON-RPC 2.0 MCP stdio client with strict timeouts."""

    def __init__(self, command: str, args: list[str], env: dict[str, str] | None = None) -> None:
        self._proc = subprocess.Popen(
            [command, *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._lock = threading.Lock()
        self._next_id = 1
        self._pending: dict[int, queue.Queue[dict[str, Any]]] = {}
        self._closed = False
        self._reader = threading.Thread(target=self._read_loop, name="TaraMcpChildReader", daemon=True)
        self._reader.start()

    @property
    def alive(self) -> bool:
        return (not self._closed) and (self._proc.poll() is None)

    def _read_loop(self) -> None:
        assert self._proc.stdout is not None
        try:
            for raw_line in self._proc.stdout:
                line = raw_line.strip()
                if not line or not line.startswith("{"):
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                req_id = msg.get("id")
                if req_id is not None:
                    with self._lock:
                        q = self._pending.pop(req_id, None)
                    if q is not None:
                        q.put(msg)
        except Exception:
            pass
        finally:
            # Wake any waiting callers if child process exited unexpectedly
            with self._lock:
                for q in self._pending.values():
                    q.put({"error": {"message": "Child MCP server exited unexpectedly."}})
                self._pending.clear()

    def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any]:
        if not self.alive:
            raise RuntimeError("Child MCP process is not running.")
        assert self._proc.stdin is not None
        resp_q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
        with self._lock:
            req_id = self._next_id
            self._next_id += 1
            self._pending[req_id] = resp_q
            payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
            self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self._proc.stdin.flush()

        try:
            msg = resp_q.get(timeout=timeout)
        except queue.Empty as exc:
            with self._lock:
                self._pending.pop(req_id, None)
            raise TimeoutError(f"Child MCP timed out after {timeout}s on '{method}'.") from exc

        if "error" in msg and msg["error"] is not None:
            err = msg["error"]
            detail = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise RuntimeError(f"MCP error ({method}): {detail}")
        return msg.get("result") or {}

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        if not self.alive:
            return
        assert self._proc.stdin is not None
        with self._lock:
            payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
            self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self._proc.stdin.flush()

    def initialize(self, timeout: float = 15.0) -> dict[str, Any]:
        res = self.request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "tara-router", "version": "1.0.0"},
            },
            timeout=timeout,
        )
        self.notify("notifications/initialized", {})
        return res

    def close(self) -> None:
        self._closed = True
        try:
            if self._proc.stdin:
                self._proc.stdin.close()
        except Exception:
            pass
        if self._proc.poll() is None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=3)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass


class LazyMCPManager:
    """Spawns child MCP servers strictly on demand, caches tool schemas, and sleeps idle ones."""

    def __init__(self, registry_path: Path | None = None) -> None:
        self._registry_path = registry_path
        self._live: dict[str, tuple[_StdioMcpClient, float]] = {}
        self._schema_cache: dict[str, list[dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def list_modules(self) -> list[dict[str, Any]]:
        reg = load_registry(self._registry_path)
        catalog: list[dict[str, Any]] = []
        with self._lock:
            for name, cfg in sorted(reg.items()):
                entry = self._live.get(name)
                alive = entry is not None and entry[0].alive
                catalog.append(
                    {
                        "module": name,
                        "description": cfg.get("description") or f"On-demand MCP module '{name}'.",
                        "transport": cfg.get("transport", "stdio"),
                        "status": "running" if alive else "sleeping",
                        "cached_tool_count": len(self._schema_cache.get(name, [])),
                    }
                )
        return catalog

    def _reap_idle(self) -> None:
        reg = load_registry(self._registry_path)
        now = time.monotonic()
        to_close: list[str] = []
        with self._lock:
            for name, (client, last_used) in list(self._live.items()):
                timeout = float((reg.get(name) or {}).get("idle_timeout_sec", 600))
                if (not client.alive) or (now - last_used) > timeout:
                    to_close.append(name)
        for name in to_close:
            self.close_module(name)

    def close_module(self, name: str) -> None:
        with self._lock:
            entry = self._live.pop(name, None)
        if entry is not None:
            entry[0].close()

    def _ensure_awake(self, name: str) -> _StdioMcpClient:
        self._reap_idle()
        with self._lock:
            existing = self._live.get(name)
            if existing is not None and existing[0].alive:
                self._live[name] = (existing[0], time.monotonic())
                return existing[0]

        reg = load_registry(self._registry_path)
        cfg = reg.get(name)
        if not cfg:
            avail = ", ".join(sorted(reg.keys())) or "(none registered)"
            raise ValueError(f"Unknown MCP module '{name}'. Available modules: {avail}")

        transport = cfg.get("transport", "stdio")
        if transport != "stdio":
            raise ValueError(
                f"Module '{name}' uses '{transport}' transport; keep HTTP/SSE MCPs configured directly or via mcp-remote."
            )

        cmd = cfg.get("command")
        if not cmd:
            raise ValueError(f"Module '{name}' has no 'command' configured.")
        env = dict(os.environ)
        if isinstance(cfg.get("env"), dict):
            env.update({str(k): str(v) for k, v in cfg["env"].items()})

        client = _StdioMcpClient(str(cmd), [str(a) for a in (cfg.get("args") or [])], env=env)
        try:
            client.initialize(timeout=15.0)
        except Exception:
            client.close()
            raise

        with self._lock:
            self._live[name] = (client, time.monotonic())
        return client

    def inspect_module(self, name: str, *, force_refresh: bool = False) -> dict[str, Any]:
        if not force_refresh and name in self._schema_cache:
            return {"module": name, "cached": True, "tools": self._schema_cache[name]}

        client = self._ensure_awake(name)
        res = client.request("tools/list", {}, timeout=15.0)
        tools: list[dict[str, Any]] = []
        for t in res.get("tools") or []:
            tools.append(
                {
                    "name": t.get("name", ""),
                    "description": str(t.get("description") or "").strip()[:240],
                    "input_schema": t.get("inputSchema") or {},
                }
            )
        self._schema_cache[name] = tools
        with self._lock:
            if name in self._live:
                self._live[name] = (client, time.monotonic())
        return {"module": name, "cached": False, "tools": tools}

    def call_module(
        self, name: str, tool_name: str, arguments: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        client = self._ensure_awake(name)
        try:
            res = client.request(
                "tools/call",
                {"name": tool_name, "arguments": arguments or {}},
                timeout=45.0,
            )
        except Exception:
            self.close_module(name)
            client = self._ensure_awake(name)
            res = client.request(
                "tools/call",
                {"name": tool_name, "arguments": arguments or {}},
                timeout=45.0,
            )

        with self._lock:
            if name in self._live:
                self._live[name] = (client, time.monotonic())

        content_items: list[Any] = []
        for item in res.get("content") or []:
            if isinstance(item, dict) and "text" in item:
                content_items.append(item["text"])
            else:
                content_items.append(item)

        return {
            "module": name,
            "tool": tool_name,
            "is_error": bool(res.get("isError", False)),
            "content": content_items,
        }


mcp = MCPServer(
    "tara-router",
    instructions=(
        "Lazy on-demand MCP Router for Project TARA. Heavy MCP servers (like blender, filmcraft, "
        "graphify, context7, filesystem) stay dormant to keep inference fast. "
        "Use mcp_list_modules() to see available dormant modules, mcp_inspect_module(module_name) "
        "to inspect a module's tools, and mcp_call_module(module_name, tool_name, arguments) to wake "
        "and invoke a tool strictly when needed."
    ),
)

_manager = LazyMCPManager()


@mcp.tool()
def mcp_list_modules() -> str:
    """List all dormant and active on-demand MCP modules with 1-line descriptions."""
    return json.dumps({"modules": _manager.list_modules()}, ensure_ascii=False, indent=2)


@mcp.tool()
def mcp_inspect_module(module_name: str, force_refresh: bool = False) -> str:
    """Wake a dormant MCP module (if needed) and return its available tool names and schemas.

    Args:
        module_name: Name of the module from mcp_list_modules (e.g. 'blender', 'filmcraft', 'context7').
        force_refresh: Set True to bypass schema cache.
    """
    res = _manager.inspect_module(module_name, force_refresh=force_refresh)
    return json.dumps(res, ensure_ascii=False, indent=2)


@mcp.tool()
def mcp_call_module(
    module_name: str,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
) -> str:
    """Wake an on-demand MCP module if sleeping and execute one of its tools.

    Args:
        module_name: Module name from mcp_list_modules.
        tool_name: Tool name discovered via mcp_inspect_module.
        arguments: JSON object of arguments for that tool.
    """
    res = _manager.call_module(module_name, tool_name, arguments=arguments or {})
    return json.dumps(res, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    mcp.run()
