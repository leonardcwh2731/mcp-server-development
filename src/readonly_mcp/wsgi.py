"""A small WSGI app that serves the MCP endpoint and the OAuth routes claude.ai uses.

Production mounts the same routes inside its main web service. Routes avoid an ``/oauth/``
prefix there because that prefix belongs to another service on the same domain.

Run locally with ``python -m readonly_mcp.wsgi`` (standard-library server, demo data, mock
Google sign-in). A real claude.ai connector needs a public HTTPS URL and the real Google
adapter.
"""

from __future__ import annotations

import hmac
import json
import os
import urllib.parse
from typing import Any, Callable, Dict, Iterable, List, Tuple

from .oauth import OAuthError
from .server import McpServer

StartResponse = Callable[[str, List[Tuple[str, str]]], Any]

_REASONS = {200: "OK", 201: "Created", 202: "Accepted", 302: "Found", 400: "Bad Request",
            401: "Unauthorized", 403: "Forbidden", 404: "Not Found", 405: "Method Not Allowed"}


def make_app(server: McpServer, admin_secret: str = "") -> Callable[..., Iterable[bytes]]:
    """Build the WSGI callable. ``admin_secret`` protects the kill switch."""
    auth = server.auth

    def respond(start: StartResponse, status: int, body: Any = None,
                headers: Dict[str, str] = None) -> List[bytes]:
        hdrs = dict(headers or {})
        data = b""
        if body is not None:
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
        start(f"{status} {_REASONS.get(status, '')}", list(hdrs.items()))
        return [data]

    def app(environ: Dict[str, Any], start: StartResponse) -> List[bytes]:
        method, path = environ["REQUEST_METHOD"], environ.get("PATH_INFO", "")
        query = dict(urllib.parse.parse_qsl(environ.get("QUERY_STRING", "")))
        size = int(environ.get("CONTENT_LENGTH") or 0)
        raw = environ["wsgi.input"].read(size) if size else b""
        headers = {k[5:].replace("_", "-").title(): v for k, v in environ.items()
                   if k.startswith("HTTP_")}
        try:
            if path == "/.well-known/oauth-protected-resource":
                return respond(start, 200, auth.protected_resource_metadata())
            if path == "/.well-known/oauth-authorization-server":
                return respond(start, 200, auth.authorization_server_metadata())
            if path == "/mcp-auth/register" and method == "POST":
                return respond(start, 201, auth.register_client(json.loads(raw or b"{}")))
            if path == "/mcp-auth/authorize":
                return respond(start, 302, headers={"Location": auth.start_authorize(query)})
            if path == "/mcp-auth/google-callback":
                location = auth.finish_google(query.get("code", ""), query.get("state", ""))
                return respond(start, 302, headers={"Location": location})
            if path == "/mcp-auth/token" and method == "POST":
                form = dict(urllib.parse.parse_qsl(raw.decode()))
                return respond(start, 200, auth.exchange(form), {"Cache-Control": "no-store"})
            if path == "/mcp-auth/revoke-all" and method == "POST":
                given = headers.get("X-Admin-Secret", "")
                if not admin_secret or not hmac.compare_digest(given, admin_secret):
                    return respond(start, 403, {"error": "forbidden"})
                return respond(start, 200, {"revoked": auth.revoke_all()})
            if path == "/mcp" and method == "POST":
                status, extra, body = server.handle_http(headers, raw)
                return respond(start, status, body, extra)
            return respond(start, 404, {"error": "not_found"})
        except OAuthError as exc:
            return respond(start, exc.status, {"error": exc.error,
                                               "error_description": exc.description})

    return app


def main() -> None:  # pragma: no cover - manual local run
    from wsgiref.simple_server import make_server

    from .sample import build_demo_server

    server = build_demo_server(base_url="http://localhost:8765")
    print("MCP endpoint on http://localhost:8765/mcp (demo data, mock Google sign-in)")
    make_server("localhost", 8765, make_app(server, os.environ.get("MCP_ADMIN_SECRET", "")))\
        .serve_forever()


if __name__ == "__main__":  # pragma: no cover
    main()
