"""Secret scrubbing, the allowlist and the activity log for the MCP server."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from typing import Any, Dict, FrozenSet, Iterable

# Keys never returned, whatever a tool produces.
SECRET_KEYS = frozenset({"api_key", "access_token", "refresh_token", "dashboard_token",
                         "webhook_secret", "password", "client_secret"})

# Values that look like credentials are masked even inside free text.
SECRET_PATTERNS = (
    re.compile(r"\b(sk|pk|rk)[-_][A-Za-z0-9_-]{12,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{12,}=*"),
)
REDACTED = "[redacted]"


def scrub(value: Any, known_secrets: Iterable[str] = ()) -> Any:
    """Return a copy with secret keys dropped and secret-looking strings masked.

    ``known_secrets`` are exact values (for example a provider key held by the server) that
    must never appear in a reply, even if a provider echoes them back.
    """
    known = tuple(s for s in known_secrets if s and len(s) >= 8)
    if isinstance(value, dict):
        return {k: scrub(v, known) for k, v in value.items() if k.lower() not in SECRET_KEYS}
    if isinstance(value, (list, tuple)):
        return [scrub(v, known) for v in value]
    if isinstance(value, str):
        for secret in known:
            value = value.replace(secret, REDACTED)
        for pattern in SECRET_PATTERNS:
            value = pattern.sub(REDACTED, value)
    return value


def allowed_emails_from_env(name: str = "MCP_ALLOWED_EMAILS") -> FrozenSet[str]:
    """Comma-separated allowlist. Empty means nobody is allowed."""
    raw = os.environ.get(name, "")
    return frozenset(e.strip().lower() for e in raw.split(",") if e.strip())


class ActivityLog:
    """One activity row per tool call: who, which tool, arguments, ok, rows, duration.

    Production writes who called which tool into the same activity feed the operator reads
    for every other job, and adds a row for each mailbox read so it is visible. This repo
    also keeps the scrubbed arguments, the outcome and the row count.
    """

    def __init__(self, path: str = ":memory:") -> None:
        self.conn = sqlite3.connect(path, isolation_level=None)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS activity_log (at REAL, activity_type TEXT, origin TEXT,"
            " email TEXT, tool TEXT, arguments TEXT, ok INTEGER, rows INTEGER, ms INTEGER,"
            " reads_mailbox INTEGER)")

    def record(self, *, email: str, tool: str, arguments: Dict[str, Any], ok: bool,
               rows: int, ms: int, reads_mailbox: bool = False) -> None:
        self.conn.execute("INSERT INTO activity_log VALUES (?,?,?,?,?,?,?,?,?,?)",
                          (time.time(), "mcp_call", "claude", email, tool,
                           json.dumps(scrub(arguments)), int(ok), rows, ms,
                           int(reads_mailbox)))

    def entries(self) -> list:
        cur = self.conn.execute("SELECT email, tool, arguments, ok, rows, reads_mailbox"
                                " FROM activity_log ORDER BY rowid")
        keys = ("email", "tool", "arguments", "ok", "rows", "reads_mailbox")
        return [dict(zip(keys, r)) for r in cur]
