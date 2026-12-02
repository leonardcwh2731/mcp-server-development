"""Read-only lookups on third-party APIs, with the provider keys held on the server.

Claude names a provider, an endpoint and its parameters. The server adds the key from its own
environment, makes the call, and scrubs the key out of the reply. The key is never a tool
argument, so it never reaches the model or the chat.

Each provider has an allowlist of (method, path) pairs. Anything not on it is refused, which
is how "lookups only" is enforced: sending email, posting messages and CRM writes are simply
not on any list. Paid lookups still spend credits, so production meters each call.
"""

from __future__ import annotations

import os
from typing import Any, Dict, FrozenSet, Mapping, Optional, Protocol, Tuple

KILL_SWITCH = "MCP_EXTERNAL_APIS_DISABLED"

Route = Tuple[str, str]


class LookupProvider(Protocol):
    name: str
    key_env: str
    allowed: FrozenSet[Route]

    def call(self, method: str, path: str, params: Mapping[str, Any], key: str) -> Any: ...


class LookupRefused(Exception):
    """The request is not a lookup this server will make."""


class FixtureCompanyData:
    """Mock provider: a company-data API answered from fixtures.

    Like some real providers, it echoes the key back in its reply, which is exactly what the
    scrubber has to catch.
    """

    name = "company_data"
    key_env = "COMPANY_DATA_API_KEY"
    allowed: FrozenSet[Route] = frozenset({("GET", "/companies/lookup")})

    def __init__(self, companies: Mapping[str, Mapping[str, Any]]) -> None:
        self.companies = companies

    def call(self, method: str, path: str, params: Mapping[str, Any], key: str) -> Any:
        found = self.companies.get(str(params.get("domain", "")).lower())
        return {"request": {"api_key_used": key}, "company": dict(found) if found else None}


class ExternalLookups:
    """Registry of providers plus the guards every call goes through."""

    def __init__(self, providers: Tuple[LookupProvider, ...],
                 env: Optional[Mapping[str, str]] = None) -> None:
        self.providers = {p.name: p for p in providers}
        self.env = os.environ if env is None else env

    def call(self, provider: str, method: str, path: str,
             params: Mapping[str, Any]) -> Tuple[Any, str]:
        """Returns ``(reply, key)``; the caller scrubs ``key`` out of the reply."""
        if self.env.get(KILL_SWITCH) == "1":
            raise LookupRefused("third-party lookups are switched off")
        p = self.providers.get(provider)
        if p is None:
            raise LookupRefused(f"unknown provider {provider!r}")
        route = (method.upper(), path)
        if route not in p.allowed:
            raise LookupRefused(f"{route[0]} {path} is not an allowed lookup for {provider}")
        key = self.env.get(p.key_env, "")
        if not key:
            raise LookupRefused(f"{provider} is not configured on the server")
        return p.call(route[0], path, params, key), key

    def describe(self) -> Dict[str, Any]:
        return {name: sorted(f"{m} {path}" for m, path in p.allowed)
                for name, p in self.providers.items()}
