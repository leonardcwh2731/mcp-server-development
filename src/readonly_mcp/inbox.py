"""Live mailbox reads. Each call reads the client's mail at that moment and stores nothing.

Production reads Gmail with the client's own Google token (read-only scope) through a
Google OAuth app verified for restricted scopes. The message content goes back in the tool
reply only; the activity log records the tool and the query, never the content.

Two rules carried over from the rest of the system:
* A draft is never mail. A composed-but-unsent email looks exactly like a send, so drafts and
  scheduled messages are dropped.
* Bulk mail is flagged, not hidden: a message with more than ``BULK_RECIPIENTS`` recipients, or
  carrying a list-unsubscribe or bulk-precedence header, is marked ``bulk``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Protocol

BULK_RECIPIENTS = 20  # production value
NOT_MAIL_LABELS = frozenset({"DRAFT", "SCHEDULED"})


class Mailbox(Protocol):
    """Search one client's mailbox. Returns raw messages, newest first."""

    def connected(self, client_id: str) -> bool: ...

    def search(self, client_id: str, query: str, limit: int) -> List[Mapping[str, Any]]: ...


class FixtureMailbox:
    """Mock mailbox over synthetic messages, matched by a plain substring."""

    def __init__(self, path: Path) -> None:
        self.messages: Dict[str, List[Dict[str, Any]]] = json.loads(Path(path).read_text())

    def connected(self, client_id: str) -> bool:
        return client_id in self.messages

    def search(self, client_id: str, query: str, limit: int) -> List[Mapping[str, Any]]:
        needle = query.lower()
        hits = [m for m in self.messages.get(client_id, [])
                if needle in " ".join([m["from"], *m["to"], m["subject"], m["snippet"]]).lower()]
        return sorted(hits, key=lambda m: m["date"], reverse=True)[:limit]


def is_bulk(message: Mapping[str, Any]) -> bool:
    """Too many recipients, or a mailing-list header."""
    recipients = len(message.get("to", [])) + len(message.get("cc", []))
    headers = {k.lower(): str(v).lower() for k, v in (message.get("headers") or {}).items()}
    return (recipients > BULK_RECIPIENTS or "list-unsubscribe" in headers
            or headers.get("precedence") in ("bulk", "list"))


def shape(message: Mapping[str, Any]) -> Dict[str, Any]:
    """The fields a reply carries. Never the raw headers."""
    return {"date": message["date"], "from": message["from"], "to": list(message["to"]),
            "subject": message["subject"], "snippet": message["snippet"],
            "bulk": is_bulk(message)}


def not_a_draft(message: Mapping[str, Any]) -> bool:
    return not (set(message.get("labels") or ()) & NOT_MAIL_LABELS)
