"""The demo tools. Every one of them only reads.

Production exposes more tools of the same kinds: client and contact lookups, outcome metrics,
live inbox and calendar reads that store nothing, and read-only lookups on third-party APIs
with the keys held on the server. This repo ships one or two of each kind on synthetic data.

A test (``tests/test_no_writes.py``) parses this module and fails on any call named insert /
update / upsert / delete / rpc, or any SQL write keyword in a string. Adding a write tool is
meant to be a separate, deliberate decision, not something slipped in here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, NamedTuple, Optional, Tuple

from . import inbox
from .dataset import Dataset
from .external import ExternalLookups, LookupRefused
from .security import scrub

MAX_ROWS = 200  # production value: hard ceiling on rows in any reply

REACHED = ("reached_out", "replied", "meeting", "bounced")
REPLIED = ("replied", "meeting")


class ToolError(Exception):
    """A problem the caller can fix (bad argument, unknown client)."""


@dataclass(frozen=True)
class ToolContext:
    """Everything a tool may read. Nothing here has a write method."""

    dataset: Dataset
    mailbox: Optional[inbox.Mailbox] = None
    lookups: Optional[ExternalLookups] = None


def _limit(args: Mapping[str, Any], default: int = 50) -> int:
    try:
        value = int(args.get("limit", default))
    except (TypeError, ValueError) as exc:
        raise ToolError("limit must be a number") from exc
    return max(1, min(value, MAX_ROWS))


def _client(ds: Dataset, value: Any) -> Mapping[str, Any]:
    wanted = str(value or "").strip().lower()
    for client in ds.clients:
        if wanted in (client["client_id"].lower(), client["name"].lower()):
            return client
    raise ToolError(f"Unknown client {value!r}. Call list_clients first.")


def list_clients(ctx: ToolContext, args: Mapping[str, Any]) -> Dict[str, Any]:
    """Every client with its CRM and how many contacts it has."""
    rows = []
    for client in ctx.dataset.clients[: _limit(args)]:
        count = sum(1 for c in ctx.dataset.contacts if c["client_id"] == client["client_id"])
        rows.append({**client, "contacts": count})
    return {"clients": rows, "count": len(rows)}


def find_contacts(ctx: ToolContext, args: Mapping[str, Any]) -> Dict[str, Any]:
    """Contacts for one client matching a name, email or company fragment."""
    client = _client(ctx.dataset, args.get("client"))
    needle = str(args.get("query") or "").strip().lower()
    if len(needle) < 2:
        raise ToolError("query needs at least 2 characters")
    hits: List[Mapping[str, Any]] = [
        c for c in ctx.dataset.contacts
        if c["client_id"] == client["client_id"]
        and any(needle in str(c.get(k, "")).lower() for k in ("full_name", "work_email",
                                                              "company"))
    ]
    limit = _limit(args, 20)
    return {"client": client["name"], "contacts": [dict(c) for c in hits[:limit]],
            "truncated": len(hits) > limit}


def outcome_metrics(ctx: ToolContext, args: Mapping[str, Any]) -> Dict[str, Any]:
    """Suggested / reached out / replied / meetings / bounced counts for one client.

    Cumulative: a contact with a meeting also counts as replied and reached out.
    """
    client = _client(ctx.dataset, args.get("client"))
    stages = [c["outcome_stage"] for c in ctx.dataset.contacts
              if c["client_id"] == client["client_id"] and c.get("suggested_on")]
    reached = sum(s in REACHED for s in stages)
    replied = sum(s in REPLIED for s in stages)
    return {
        "client": client["name"],
        "suggested": len(stages),
        "reached_out": reached,
        "replied": replied,
        "meetings": stages.count("meeting"),
        "bounced": stages.count("bounced"),
        "reply_rate_of_reached": round(replied / reached, 3) if reached else None,
    }


def search_inbox(ctx: ToolContext, args: Mapping[str, Any]) -> Dict[str, Any]:
    """Search one client's live mailbox. Drafts are dropped and bulk mail is flagged."""
    client = _client(ctx.dataset, args.get("client"))
    query = str(args.get("query") or "").strip()
    if len(query) < 2:
        raise ToolError("query needs at least 2 characters")
    if ctx.mailbox is None or not ctx.mailbox.connected(client["client_id"]):
        raise ToolError(f"{client['name']} has not connected a mailbox.")
    limit = _limit(args, 20)
    found = ctx.mailbox.search(client["client_id"], query, limit)
    messages = [inbox.shape(m) for m in found if inbox.not_a_draft(m)]
    return {"client": client["name"], "messages": messages,
            "note": "read live, nothing stored; drafts excluded"}


def third_party_lookup(ctx: ToolContext, args: Mapping[str, Any]) -> Dict[str, Any]:
    """A read-only lookup on a third-party API. The key is added on the server."""
    if ctx.lookups is None:
        raise ToolError("no third-party providers are configured")
    params = args.get("params") or {}
    if not isinstance(params, dict):
        raise ToolError("params must be an object")
    try:
        reply, key = ctx.lookups.call(str(args.get("provider", "")),
                                      str(args.get("method", "GET")),
                                      str(args.get("path", "")), params)
    except LookupRefused as exc:
        raise ToolError(str(exc)) from exc
    return {"provider": args.get("provider"), "result": scrub(reply, known_secrets=[key])}


def _schema(props: Dict[str, Any], required: Tuple[str, ...] = ()) -> Dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(required)}


_LIMIT = {"type": "integer", "description": f"Max rows (1-{MAX_ROWS})."}
_CLIENT = {"type": "string", "description": "Client id or name."}

ToolFn = Callable[[ToolContext, Mapping[str, Any]], Dict[str, Any]]


class Tool(NamedTuple):
    name: str
    description: str
    schema: Dict[str, Any]
    fn: ToolFn
    reads_mailbox: bool = False


TOOLS: Tuple[Tool, ...] = (
    Tool("list_clients", "List every client and its contact count.",
         _schema({"limit": _LIMIT}), list_clients),
    Tool("find_contacts", "Find a client's contacts by name, email or company fragment.",
         _schema({"client": _CLIENT, "query": {"type": "string"}, "limit": _LIMIT},
                 ("client", "query")), find_contacts),
    Tool("outcome_metrics", "Outcome counts for one client's suggested contacts.",
         _schema({"client": _CLIENT}, ("client",)), outcome_metrics),
    Tool("search_inbox", "Search a client's live mailbox (read-only, nothing stored).",
         _schema({"client": _CLIENT, "query": {"type": "string"}, "limit": _LIMIT},
                 ("client", "query")), search_inbox, reads_mailbox=True),
    Tool("third_party_lookup", "Read-only lookup on a third-party API; key stays on server.",
         _schema({"provider": {"type": "string"}, "method": {"type": "string"},
                  "path": {"type": "string"}, "params": {"type": "object"}},
                 ("provider", "path")), third_party_lookup),
)
