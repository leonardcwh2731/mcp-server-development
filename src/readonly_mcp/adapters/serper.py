"""Serper (Google search API) as a read-only third-party lookup.

Real :class:`~readonly_mcp.external.LookupProvider`. The key comes from the server's
environment; the tool never sees it. Billing model: charged per search.
"""

from __future__ import annotations

from typing import Any, FrozenSet, Mapping, Optional, Tuple

from ._http import Opener, send

BASE_URL = "https://google.serper.dev"


class SerperLookup:
    name = "serper"
    key_env = "SERPER_API_KEY"
    allowed: FrozenSet[Tuple[str, str]] = frozenset({("POST", "/search"), ("POST", "/news")})

    def __init__(self, opener: Optional[Opener] = None) -> None:
        self.opener = opener

    def call(self, method: str, path: str, params: Mapping[str, Any], key: str) -> Any:
        res = send(method, BASE_URL + path, headers={"X-API-KEY": key},
                   json_body=dict(params), opener=self.opener)
        return {"status": res["status"], "body": res["json"]}
