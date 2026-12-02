"""The HTTP routes claude.ai uses, end to end through the WSGI app."""

from __future__ import annotations

import io
import json
import urllib.parse

from conftest import REDIRECT, VERIFIER

from readonly_mcp.oauth import pkce_challenge
from readonly_mcp.wsgi import make_app


def request(app, method, path, body=b"", query="", headers=None):
    environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query,
               "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body)}
    for k, v in (headers or {}).items():
        environ["HTTP_" + k.upper().replace("-", "_")] = v
    seen = {}

    def start(status, hdrs):
        seen["status"], seen["headers"] = int(status.split()[0]), dict(hdrs)

    raw = b"".join(app(environ, start))
    return seen["status"], seen["headers"], json.loads(raw) if raw else None


def test_connector_flow_over_http(server):
    app = make_app(server, admin_secret="admin-secret-for-test")
    status, _, meta = request(app, "GET", "/.well-known/oauth-authorization-server")
    assert status == 200 and meta["code_challenge_methods_supported"] == ["S256"]
    _, _, reg = request(app, "POST", "/mcp-auth/register",
                        json.dumps({"redirect_uris": [REDIRECT]}).encode())
    q = urllib.parse.urlencode({"client_id": reg["client_id"], "response_type": "code",
                                "redirect_uri": REDIRECT, "state": "s1",
                                "code_challenge": pkce_challenge(VERIFIER),
                                "code_challenge_method": "S256"})
    status, hdrs, _ = request(app, "GET", "/mcp-auth/authorize", query=q)
    pending = hdrs["Location"].split("state=")[1]
    status, hdrs, _ = request(app, "GET", "/mcp-auth/google-callback",
                              query=f"code=google-code-operator&state={pending}")
    assert status == 302 and hdrs["Location"].startswith(REDIRECT)
    code = urllib.parse.parse_qs(urllib.parse.urlparse(hdrs["Location"]).query)["code"][0]
    form = urllib.parse.urlencode({"grant_type": "authorization_code", "code": code,
                                   "client_id": reg["client_id"], "code_verifier": VERIFIER})
    status, hdrs, tok = request(app, "POST", "/mcp-auth/token", form.encode())
    assert status == 200 and hdrs["Cache-Control"] == "no-store"
    ping = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode()
    auth = {"Authorization": "Bearer " + tok["access_token"]}
    assert request(app, "POST", "/mcp", ping, headers=auth)[0] == 200
    assert request(app, "POST", "/mcp-auth/revoke-all", headers={"X-Admin-Secret": "no"})[0] \
        == 403
    request(app, "POST", "/mcp-auth/revoke-all",
            headers={"X-Admin-Secret": "admin-secret-for-test"})
    assert request(app, "POST", "/mcp", ping, headers=auth)[0] == 401


def test_stranger_is_refused_at_the_google_callback(server):
    app = make_app(server)
    _, _, reg = request(app, "POST", "/mcp-auth/register",
                        json.dumps({"redirect_uris": [REDIRECT]}).encode())
    q = urllib.parse.urlencode({"client_id": reg["client_id"], "response_type": "code",
                                "redirect_uri": REDIRECT, "code_challenge": "c",
                                "code_challenge_method": "S256"})
    pending = request(app, "GET", "/mcp-auth/authorize", query=q)[1]["Location"].split("=")[-1]
    status, _, body = request(app, "GET", "/mcp-auth/google-callback",
                              query=f"code=google-code-stranger&state={pending}")
    assert status == 403 and body["error"] == "access_denied"
