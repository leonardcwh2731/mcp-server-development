"""OAuth sign-in for the MCP server, the flow a claude.ai custom connector runs.

1. Claude calls ``/mcp`` with no token and gets a 401 that points at the metadata documents.
2. Claude registers itself (RFC 7591). Only claude.ai / claude.com or localhost redirect URIs
   are accepted, so a code can never be delivered to somebody else's site.
3. Claude sends the user to ``authorize``. We require PKCE (S256) and hand off to Google.
4. Google sends the user back. Only a Google-verified email that is on the allowlist gets a
   one-time code.
5. Claude swaps the code for a 1-hour access token and a 30-day refresh token. Using a refresh
   token rotates it. Reusing an old refresh token revokes the whole family.

Only SHA-256 hashes of codes and tokens are stored, so a read of the token table cannot be
replayed. ``revoke_all`` is the kill switch.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import sqlite3
import time
import urllib.parse
from typing import Any, Callable, Dict, Iterable, Optional, Protocol

ACCESS_TTL = 3600              # production value: 1 hour
REFRESH_TTL = 30 * 24 * 3600   # production value: 30 days
CODE_TTL = 300                 # production value: 5 minutes
PENDING_TTL = 900              # production value: 15 minutes to finish Google sign-in

ALLOWED_REDIRECT_HOSTS = frozenset({"claude.ai", "www.claude.ai", "claude.com", "www.claude.com"})
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1"})


class OAuthError(Exception):
    """An OAuth error with the standard ``error`` code and an HTTP status."""

    def __init__(self, error: str, description: str = "", status: int = 400) -> None:
        super().__init__(description or error)
        self.error, self.description, self.status = error, description, status


class IdentityProvider(Protocol):
    """Who is signing in. Production uses Google (see ``adapters/google_oauth.py``)."""

    def authorize_url(self, state: str, redirect_uri: str) -> str: ...

    def verified_email(self, code: str, redirect_uri: str) -> Optional[str]: ...


class MockGoogleSignIn:
    """Fixture identity provider: maps a Google authorization code to a verified email."""

    def __init__(self, codes: Dict[str, str]) -> None:
        self.codes = codes

    def authorize_url(self, state: str, redirect_uri: str) -> str:
        return "https://accounts.example.com/auth?" + urllib.parse.urlencode({"state": state})

    def verified_email(self, code: str, redirect_uri: str) -> Optional[str]:
        return self.codes.get(code)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def pkce_challenge(verifier: str) -> str:
    """S256 code challenge for a PKCE verifier."""
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def redirect_allowed(uri: str) -> bool:
    """https on claude.ai / claude.com, or plain http on localhost."""
    parts = urllib.parse.urlparse(uri)
    host = (parts.hostname or "").lower()
    if parts.scheme == "https" and host in ALLOWED_REDIRECT_HOSTS:
        return True
    return parts.scheme == "http" and host in LOCAL_HOSTS


class AuthServer:
    """Authorization server + resource-token check, backed by SQLite (hashes only)."""

    def __init__(self, base_url: str, identity: IdentityProvider, allowlist: Iterable[str],
                 path: str = ":memory:", clock: Callable[[], float] = time.time) -> None:
        self.base_url = base_url.rstrip("/")
        self.identity = identity
        self.allowlist = frozenset(e.strip().lower() for e in allowlist if e.strip())
        self.clock = clock
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.executescript(
            "CREATE TABLE IF NOT EXISTS clients (client_id TEXT PRIMARY KEY, redirect_uris TEXT);"
            "CREATE TABLE IF NOT EXISTS grants (token_hash TEXT PRIMARY KEY, kind TEXT,"
            " client_id TEXT, email TEXT, family_id TEXT, expires_at REAL, used_at REAL,"
            " revoked_at REAL, data TEXT);")

    # -- metadata -------------------------------------------------------------------------
    def protected_resource_metadata(self) -> Dict[str, Any]:
        return {"resource": self.base_url + "/mcp", "authorization_servers": [self.base_url],
                "bearer_methods_supported": ["header"], "scopes_supported": ["mcp"]}

    def authorization_server_metadata(self) -> Dict[str, Any]:
        b = self.base_url
        return {"issuer": b, "authorization_endpoint": b + "/mcp-auth/authorize",
                "token_endpoint": b + "/mcp-auth/token",
                "registration_endpoint": b + "/mcp-auth/register",
                "response_types_supported": ["code"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": ["none"], "scopes_supported": ["mcp"]}

    def www_authenticate(self) -> str:
        return (f'Bearer resource_metadata="{self.base_url}/.well-known/'
                'oauth-protected-resource", scope="mcp"')

    # -- storage --------------------------------------------------------------------------
    def _store(self, kind: str, token: str, ttl: int, *, client_id: str, email: str = "",
               family_id: str = "", data: Optional[Dict[str, Any]] = None) -> None:
        self.db.execute("INSERT INTO grants VALUES (?,?,?,?,?,?,NULL,NULL,?)",
                        (_hash(token), kind, client_id, email, family_id,
                         self.clock() + ttl, json.dumps(data or {})))

    def _take(self, kind: str, token: str, *, consume: bool) -> Dict[str, Any]:
        row = self.db.execute(
            "SELECT token_hash, client_id, email, family_id, expires_at, used_at, revoked_at,"
            " data FROM grants WHERE token_hash=? AND kind=?",
            (_hash(token or ""), kind)).fetchone()
        if row is None:
            raise OAuthError("invalid_grant", f"unknown {kind}")
        h, client_id, email, family, expires, used, revoked, data = row
        if revoked or used:
            if kind == "refresh":  # a reused refresh token means it leaked: kill the family
                self.revoke_family(family)
            raise OAuthError("invalid_grant", f"{kind} already used or revoked")
        if expires < self.clock():
            raise OAuthError("invalid_grant", f"{kind} expired")
        if consume:  # conditional update: only one caller can consume it
            done = self.db.execute("UPDATE grants SET used_at=? WHERE token_hash=? AND used_at IS"
                                   " NULL", (self.clock(), h)).rowcount
            if not done:
                raise OAuthError("invalid_grant", f"{kind} already used")
        return {"client_id": client_id, "email": email, "family_id": family,
                "data": json.loads(data)}

    def revoke_family(self, family_id: str) -> None:
        self.db.execute("UPDATE grants SET revoked_at=? WHERE family_id=? AND revoked_at IS NULL",
                        (self.clock(), family_id))

    def revoke_all(self) -> int:
        """Kill switch: revoke every live access and refresh token. Returns how many."""
        return self.db.execute(
            "UPDATE grants SET revoked_at=? WHERE revoked_at IS NULL AND kind IN"
            " ('access','refresh')", (self.clock(),)).rowcount

    def stored_values(self) -> list:
        """Everything in the token table (for tests: proves no plaintext token is kept)."""
        return [v for row in self.db.execute("SELECT * FROM grants") for v in row]

    # -- flow -----------------------------------------------------------------------------
    def register_client(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """RFC 7591 dynamic client registration, limited to claude.ai / localhost redirects."""
        uris = body.get("redirect_uris") or []
        if not isinstance(uris, list) or not uris:
            raise OAuthError("invalid_redirect_uri", "redirect_uris is required")
        if not all(isinstance(u, str) and redirect_allowed(u) for u in uris):
            raise OAuthError("invalid_redirect_uri", "only claude.ai, claude.com or localhost")
        client_id = "mcp-" + secrets.token_urlsafe(12)
        self.db.execute("INSERT INTO clients VALUES (?,?)", (client_id, json.dumps(uris)))
        return {"client_id": client_id, "redirect_uris": uris,
                "token_endpoint_auth_method": "none"}

    def start_authorize(self, args: Dict[str, str]) -> str:
        """Check Claude's request and return the Google sign-in URL."""
        row = self.db.execute("SELECT redirect_uris FROM clients WHERE client_id=?",
                              (args.get("client_id", ""),)).fetchone()
        if row is None:
            raise OAuthError("invalid_client", "unknown client_id", 401)
        if args.get("response_type") != "code":
            raise OAuthError("unsupported_response_type", "response_type must be code")
        if args.get("redirect_uri") not in json.loads(row[0]):
            raise OAuthError("invalid_request", "redirect_uri is not registered")
        if not args.get("code_challenge") or args.get("code_challenge_method") != "S256":
            raise OAuthError("invalid_request", "PKCE with S256 is required")
        pending = secrets.token_urlsafe(24)
        self._store("pending", pending, PENDING_TTL, client_id=args["client_id"],
                    data={k: args.get(k, "") for k in ("redirect_uri", "state",
                                                       "code_challenge")})
        return self.identity.authorize_url(pending, self.base_url + "/mcp-auth/google-callback")

    def finish_google(self, code: str, state: str) -> str:
        """Google sent the user back. Returns the redirect to Claude with a one-time code."""
        pending = self._take("pending", state, consume=True)
        email = (self.identity.verified_email(
            code, self.base_url + "/mcp-auth/google-callback") or "").lower()
        if not email or email not in self.allowlist:
            raise OAuthError("access_denied", "this account may not use the connector", 403)
        one_time = secrets.token_urlsafe(32)
        self._store("code", one_time, CODE_TTL, client_id=pending["client_id"], email=email,
                    family_id=secrets.token_hex(16), data=pending["data"])
        query = {"code": one_time}
        if pending["data"].get("state"):
            query["state"] = pending["data"]["state"]
        return pending["data"]["redirect_uri"] + "?" + urllib.parse.urlencode(query)

    def _issue(self, client_id: str, email: str, family_id: str) -> Dict[str, Any]:
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(40)
        self._store("access", access, ACCESS_TTL, client_id=client_id, email=email,
                    family_id=family_id)
        self._store("refresh", refresh, REFRESH_TTL, client_id=client_id, email=email,
                    family_id=family_id)
        return {"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_TTL,
                "refresh_token": refresh, "scope": "mcp"}

    def exchange(self, form: Dict[str, str]) -> Dict[str, Any]:
        """The token endpoint: authorization_code (with PKCE) or refresh_token (rotating)."""
        grant = form.get("grant_type")
        if grant == "authorization_code":
            code = self._take("code", form.get("code", ""), consume=True)
            if code["client_id"] != form.get("client_id"):
                raise OAuthError("invalid_grant", "code was issued to another client")
            if pkce_challenge(form.get("code_verifier", "")) != code["data"]["code_challenge"]:
                raise OAuthError("invalid_grant", "PKCE verifier does not match")
            return self._issue(code["client_id"], code["email"], code["family_id"])
        if grant == "refresh_token":
            old = self._take("refresh", form.get("refresh_token", ""), consume=True)
            if old["email"] not in self.allowlist:
                raise OAuthError("invalid_grant", "account no longer allowed")
            return self._issue(old["client_id"], old["email"], old["family_id"])
        raise OAuthError("unsupported_grant_type", str(grant))

    def check_access(self, token: Optional[str]) -> Optional[str]:
        """The signed-in email for a live, allowed access token, else None. Never raises."""
        if not token:
            return None
        try:
            grant = self._take("access", token, consume=False)
        except OAuthError:
            return None
        return grant["email"] if grant["email"] in self.allowlist else None
