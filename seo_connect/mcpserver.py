"""A small MCP (Model Context Protocol) server: Claude calls SEO Connect's tools over HTTP.

Streamable HTTP transport, stateless, JSON responses only: every POST /mcp carries one JSON-RPC message
(or a batch) and gets its answer in the response body. There is no server-to-client stream, so GET /mcp is
refused with 405, as the spec allows. Methods: initialize, ping, tools/list, tools/call; notifications get 202.

The tools themselves live in server.py (they need the app's stores); this module only speaks the protocol.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # newest first

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603


class ToolError(Exception):
    """A failure the model should read and act on (bad project, not found, no permission)."""


@dataclass
class Tool:
    name: str
    description: str
    run: Callable[[dict[str, Any], Any], Awaitable[Any]]  # (arguments, caller) -> JSON-able result
    properties: dict[str, Any] = field(default_factory=dict)
    required: list[str] = field(default_factory=list)
    permission: frozenset[str] = frozenset()  # caller needs one of these; empty = any signed-in account
    read_only: bool = True  # False for tools that save something (research runs, calendars, posts)

    def schema(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description,
                "inputSchema": {"type": "object", "properties": self.properties, "required": self.required,
                                "additionalProperties": False},
                "annotations": {"readOnlyHint": self.read_only, "destructiveHint": False, "openWorldHint": False}}


class McpServer:
    def __init__(self, name: str, version: str, instructions: str, tools: list[Tool],
                 allowed: Callable[[Any, frozenset[str]], bool], *, title: str | None = None,
                 icons: Callable[[], list[dict[str, Any]]] | None = None, website: Callable[[], str] | None = None) -> None:
        self.info = {"name": name, "version": version, **({"title": title} if title else {})}
        self.icons = icons  # serverInfo.icons (MCP 2025-11-25): the logo clients show for this connector
        self.website = website
        self.instructions = instructions
        self.tools = {t.name: t for t in tools}
        self.allowed = allowed  # (caller, permission tags) -> may the caller use the tool

    def server_info(self) -> dict[str, Any]:
        info = dict(self.info)
        if self.icons and (icons := self.icons()):
            info["icons"] = icons
        if self.website and (url := self.website()):
            info["websiteUrl"] = url
        return info

    def visible(self, caller: Any) -> list[Tool]:
        return [t for t in self.tools.values() if not t.permission or self.allowed(caller, t.permission)]

    async def handle(self, message: Any, caller: Any) -> dict[str, Any] | None:
        """One JSON-RPC message in, its response out (None for notifications and responses)."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            if isinstance(message, dict) and ("result" in message or "error" in message):
                return None  # a client's response to us: we never send requests, nothing to do
            return _error(message.get("id") if isinstance(message, dict) else None, INVALID_REQUEST, "Invalid request")
        if "id" not in message:
            return None  # notification (e.g. notifications/initialized)
        mid, method, params = message["id"], message["method"], message.get("params") or {}
        if not isinstance(params, dict):
            return _error(mid, INVALID_PARAMS, "params must be an object")
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
            return _result(mid, {"protocolVersion": version, "capabilities": {"tools": {"listChanged": False}},
                                 "serverInfo": self.server_info(), "instructions": self.instructions})
        if method == "ping":
            return _result(mid, {})
        if method == "tools/list":
            return _result(mid, {"tools": [t.schema() for t in self.visible(caller)]})
        if method == "tools/call":
            return await self._call(mid, params, caller)
        return _error(mid, METHOD_NOT_FOUND, f"Method not found: {method}")

    async def _call(self, mid: Any, params: dict[str, Any], caller: Any) -> dict[str, Any]:
        tool = self.tools.get(params.get("name"))
        if tool is None:
            return _error(mid, INVALID_PARAMS, f"Unknown tool: {params.get('name')}")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            return _error(mid, INVALID_PARAMS, "arguments must be an object")
        missing = [k for k in tool.required if args.get(k) in (None, "", [])]
        unknown = [k for k in args if k not in tool.properties]
        if missing or unknown:
            return _error(mid, INVALID_PARAMS, "; ".join(
                ([f"missing: {', '.join(missing)}"] if missing else []) + ([f"unknown: {', '.join(unknown)}"] if unknown else [])))
        if tool.permission and not self.allowed(caller, tool.permission):
            return _result(mid, _text("Your account doesn't have permission for this. Ask an admin to update your role.",
                                      error=True))
        try:
            data = await tool.run(args, caller)
        except ToolError as exc:
            return _result(mid, _text(str(exc), error=True))
        except Exception:  # noqa: BLE001 - never leak internals to the model; the server log has the trace
            import logging
            logging.getLogger("mcp").exception("tool %s failed", tool.name)
            return _result(mid, _text(f"{tool.name} failed on the server. Try again later.", error=True))
        return _result(mid, _text(json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)))


def _text(text: str, error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": error}


def _result(mid: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _error(mid: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}
