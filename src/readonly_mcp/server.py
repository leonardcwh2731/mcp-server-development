"""MCP "Streamable HTTP" handler, stateless, hand-written JSON-RPC 2.0.

The client POSTs one JSON-RPC message (or a batch) and gets ``application/json`` back. Only the
methods a tool-calling client needs are implemented: ``initialize``, ``ping``, ``tools/list``
and ``tools/call``. Notifications get an empty 202. Written by hand rather than with an SDK so
it runs on Python 3.9 inside an ordinary synchronous web app.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple

from .oauth import AuthServer
from .security import ActivityLog, scrub
from .tools import TOOLS, ToolContext, ToolError

SERVER_NAME = "readonly-mcp"
SERVER_VERSION = "0.1.0"
SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_CELL_CHARS = 4000      # production value: one long cell cannot flood the reply
MAX_REPLY_CHARS = 200_000  # production value: whole tool result

_BY_NAME = {t.name: t for t in TOOLS}

HttpResponse = Tuple[int, Dict[str, str], Optional[Any]]


def _ok(mid: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _err(mid: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def clip(value: Any) -> Any:
    """Cut any string longer than ``MAX_CELL_CHARS``, at any depth."""
    if isinstance(value, dict):
        return {k: clip(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clip(v) for v in value]
    if isinstance(value, str) and len(value) > MAX_CELL_CHARS:
        return value[:MAX_CELL_CHARS] + f"... [cut, {len(value)} chars total]"
    return value


def _row_count(result: Any) -> int:
    if isinstance(result, dict):
        return sum(len(v) for v in result.values() if isinstance(v, list))
    return 0


class McpServer:
    """Wires the tool context, sign-in check and activity log to the JSON-RPC surface."""

    def __init__(self, ctx: ToolContext, auth: AuthServer, activity: ActivityLog) -> None:
        self.ctx = ctx
        self.auth = auth
        self.activity = activity

    def call_tool(self, email: str, name: str, arguments: Mapping[str, Any]) -> Dict[str, Any]:
        """Run one tool. Errors become an ``isError`` result, never a server crash."""
        started = time.monotonic()
        tool = _BY_NAME.get(name)
        ok, rows = False, 0
        try:
            if tool is None:
                text = f"Unknown tool {name!r}."
            else:
                result = clip(scrub(tool.fn(self.ctx, arguments)))
                rows, ok = _row_count(result), True
                text = json.dumps(result, default=str, indent=1)
                if len(text) > MAX_REPLY_CHARS:
                    text = text[:MAX_REPLY_CHARS] + "\n[reply cut - narrow the query]"
        except ToolError as exc:
            text = str(exc)
        except Exception as exc:  # report, never crash the server
            text = f"{type(exc).__name__}: {exc}"
        self.activity.record(email=email, tool=str(name), arguments=dict(arguments), ok=ok,
                             rows=rows, ms=int((time.monotonic() - started) * 1000),
                             reads_mailbox=bool(tool and tool.reads_mailbox))
        return {"content": [{"type": "text", "text": text}], "isError": not ok}

    def handle_message(self, email: str, msg: Any) -> Optional[Dict[str, Any]]:
        """Handle one JSON-RPC message. Returns None for a notification."""
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
            return _err(msg.get("id") if isinstance(msg, dict) else None, -32600,
                        "Invalid Request")
        if "id" not in msg:
            return None
        method, mid, params = msg["method"], msg["id"], msg.get("params") or {}
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = asked if asked in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[0]
            return _ok(mid, {"protocolVersion": version,
                             "capabilities": {"tools": {"listChanged": False}},
                             "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION}})
        if method == "ping":
            return _ok(mid, {})
        if method == "tools/list":
            return _ok(mid, {"tools": [
                {"name": t.name, "description": t.description, "inputSchema": t.schema,
                 "annotations": {"readOnlyHint": True, "destructiveHint": False}}
                for t in TOOLS]})
        if method == "tools/call":
            return _ok(mid, self.call_tool(email, params.get("name"),
                                           params.get("arguments") or {}))
        return _err(mid, -32601, f"Method not found: {method}")

    def handle_http(self, headers: Mapping[str, str], body: bytes) -> HttpResponse:
        """Full HTTP step: bearer check, parse, dispatch. Returns (status, headers, json)."""
        lowered = {k.lower(): v for k, v in headers.items()}
        auth = lowered.get("authorization", "")
        token = auth.split(" ", 1)[1].strip() if auth.lower().startswith("bearer ") else None
        email = self.auth.check_access(token)
        if email is None:
            return (401, {"WWW-Authenticate": self.auth.www_authenticate()},
                    {"error": "unauthorized"})
        try:
            payload = json.loads(body)
        except ValueError:
            return 400, {}, _err(None, -32700, "Parse error")
        if isinstance(payload, list):
            out: List[Dict[str, Any]] = [
                r for r in (self.handle_message(email, m) for m in payload) if r is not None]
            return (200, {}, out) if out else (202, {}, None)
        reply = self.handle_message(email, payload)
        return (200, {}, reply) if reply is not None else (202, {}, None)
