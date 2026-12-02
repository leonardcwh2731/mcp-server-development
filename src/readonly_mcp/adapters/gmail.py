"""Gmail read adapter: a live mailbox search with a read-only token. Nothing is stored.

Real :class:`~readonly_mcp.inbox.Mailbox`. ``token_for(client_id)`` returns a current access
token for the client's own Google account (scope ``gmail.readonly``), or None when the client
has not connected one. Drafts are excluded in the query and again by label in the tool.
"""

from __future__ import annotations

import urllib.parse
from typing import Any, Callable, Dict, List, Mapping, Optional

from ._http import Opener, send

API = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
HEADERS = ("From", "To", "Cc", "Subject", "Date", "List-Unsubscribe", "Precedence")


def _addresses(value: str) -> List[str]:
    return [a.strip() for a in value.split(",") if a.strip()]


class GmailMailbox:
    def __init__(self, token_for: Callable[[str], Optional[str]],
                 opener: Optional[Opener] = None) -> None:
        self.token_for = token_for
        self.opener = opener

    def connected(self, client_id: str) -> bool:
        return bool(self.token_for(client_id))

    def search(self, client_id: str, query: str, limit: int) -> List[Mapping[str, Any]]:
        auth = {"Authorization": f"Bearer {self.token_for(client_id)}"}
        listing = send("GET", API + "?" + urllib.parse.urlencode(
            {"q": f"{query} -in:drafts", "maxResults": limit}),
            headers=auth, opener=self.opener)["json"] or {}
        out = []
        for ref in listing.get("messages") or []:
            params = [("format", "metadata")] + [("metadataHeaders", h) for h in HEADERS]
            msg = send("GET", f"{API}/{ref['id']}?" + urllib.parse.urlencode(params),
                       headers=auth, opener=self.opener)["json"] or {}
            hdrs: Dict[str, str] = {h["name"]: h["value"]
                                    for h in (msg.get("payload") or {}).get("headers", [])}
            out.append({"date": hdrs.get("Date", ""), "from": hdrs.get("From", ""),
                        "to": _addresses(hdrs.get("To", "")),
                        "cc": _addresses(hdrs.get("Cc", "")),
                        "subject": hdrs.get("Subject", ""), "snippet": msg.get("snippet", ""),
                        "labels": msg.get("labelIds") or [],
                        "headers": {k: v for k, v in hdrs.items()
                                    if k in ("List-Unsubscribe", "Precedence")}})
        return out
