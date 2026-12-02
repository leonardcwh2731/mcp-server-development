"""End-to-end demo on synthetic fixtures. No keys, no network.

Talks to the server the way claude.ai does as a custom connector: discover, register, sign in
with (mock) Google, then call tools over JSON-RPC.
"""

from __future__ import annotations

import json
import urllib.parse
from typing import Any, Dict, Optional

from readonly_mcp.dataset import SAMPLE_DIR
from readonly_mcp.oauth import OAuthError, pkce_challenge
from readonly_mcp.sample import DEMO_PROVIDER_KEY, build_demo_server

REDIRECT = "https://claude.ai/api/mcp/auth_callback"
VERIFIER = "demo-pkce-verifier-0123456789-abcdefghijklmnop"


def heading(text: str) -> None:
    print(f"\n=== {text} " + "=" * max(0, 70 - len(text)))


def main() -> None:
    server = build_demo_server()
    auth = server.auth

    def rpc(token: Optional[str], method: str, params: Dict[str, Any] = None) -> Any:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method,
                           "params": params or {}}).encode()
        return server.handle_http(headers, body)

    heading("1. Claude finds the connector and signs in")
    status, headers, _ = rpc(None, "tools/list")
    pointer = headers["WWW-Authenticate"].split("/.well-known/")[1].split('"')[0]
    print(f"  call with no token            -> {status}, points to {pointer}")
    try:
        auth.register_client({"redirect_uris": ["https://elsewhere.example.com/cb"]})
    except OAuthError as exc:
        print(f"  register a non-Claude redirect -> refused ({exc.error})")
    client_id = auth.register_client({"redirect_uris": [REDIRECT]})["client_id"]
    print(f"  register claude.ai redirect   -> client {client_id[:8]}...")

    def sign_in(google_code: str) -> Optional[Dict[str, Any]]:
        url = auth.start_authorize({
            "client_id": client_id, "response_type": "code", "redirect_uri": REDIRECT,
            "state": "s", "code_challenge": pkce_challenge(VERIFIER),
            "code_challenge_method": "S256"})
        try:
            back = auth.finish_google(google_code, url.split("state=")[1])
        except OAuthError as exc:
            return {"refused": exc.error}
        code = urllib.parse.parse_qs(urllib.parse.urlparse(back).query)["code"][0]
        return auth.exchange({"grant_type": "authorization_code", "code": code,
                              "client_id": client_id, "code_verifier": VERIFIER})

    print(f"  Google sign-in, not allowed   -> {sign_in('google-code-stranger')}")
    tokens = sign_in("google-code-operator")
    tok = tokens["access_token"]
    print(f"  Google sign-in, allowed       -> access token for {tokens['expires_in']}s "
          "+ refresh token")

    heading("2. Tools over JSON-RPC (every one read-only)")
    init = rpc(tok, "initialize", {"protocolVersion": "2025-06-18"})[2]["result"]
    print(f"  initialize                    -> {init['serverInfo']['name']} "
          f"protocol {init['protocolVersion']}")
    names = [t["name"] for t in rpc(tok, "tools/list")[2]["result"]["tools"]]
    print(f"  tools/list                    -> {names}")

    def call(name: str, args: Dict[str, Any]) -> Any:
        res = rpc(tok, "tools/call", {"name": name, "arguments": args})[2]["result"]
        text = res["content"][0]["text"]
        return res["isError"], (text if res["isError"] else json.loads(text))

    _, out = call("list_clients", {})
    print(f"  list_clients (first row)      -> {out['clients'][0]}")
    print("    note: the client's dashboard token was scrubbed from the reply")
    _, out = call("outcome_metrics", {"client": "Demo Agency A"})
    print(f"  outcome_metrics               -> {out}")
    _, out = call("find_contacts", {"client": "client-3", "query": "an", "limit": 5000})
    print(f"  find_contacts(limit=5000)     -> {len(out['contacts'])} rows (cap is 200); "
          f"first: {out['contacts'][0]['full_name']}, {out['contacts'][0]['company']}")

    heading("3. Live inbox read: nothing stored, drafts dropped, bulk flagged")
    _, out = call("search_inbox", {"client": "Demo Agency A", "query": "example"})
    for m in out["messages"]:
        print(f"  {m['date'][:10]}  {m['subject'][:36]:<36} bulk={m['bulk']}")
    print("  (the unsent draft in the fixture mailbox is not listed)")
    err, text = call("search_inbox", {"client": "Demo Agency B", "query": "hello"})
    print(f"  client with no mailbox        -> isError={err}: {text}")

    heading("4. Third-party lookup: key added and scrubbed on the server")
    domain = next(iter(json.loads((SAMPLE_DIR / "lookups.json").read_text())))
    _, out = call("third_party_lookup", {"provider": "company_data",
                                         "path": "/companies/lookup",
                                         "params": {"domain": domain}})
    print(f"  GET /companies/lookup         -> {out['result']}")
    print(f"    key in reply? {DEMO_PROVIDER_KEY in json.dumps(out)}")
    err, text = call("third_party_lookup", {"provider": "company_data", "method": "POST",
                                            "path": "/companies/lookup"})
    print(f"  POST (not a lookup)           -> isError={err}: {text}")
    err, text = call("delete_contact", {"id": 1})
    print(f"  delete_contact                -> isError={err}: {text}")

    heading("5. Tokens: rotation, reuse detection, kill switch")
    fresh = auth.exchange({"grant_type": "refresh_token", "client_id": client_id,
                           "refresh_token": tokens["refresh_token"]})
    print("  refresh                       -> new access + refresh pair; old refresh used up")
    try:
        auth.exchange({"grant_type": "refresh_token", "client_id": client_id,
                       "refresh_token": tokens["refresh_token"]})
    except OAuthError as exc:
        print(f"  replay the old refresh token  -> refused ({exc.description}); "
              f"new token now valid: {auth.check_access(fresh['access_token']) is not None}")
    new = sign_in("google-code-operator")
    print(f"  kill switch                   -> revoked {auth.revoke_all()} tokens; "
          f"call now -> {rpc(new['access_token'], 'ping')[0]}")

    heading("Activity log (one row per tool call)")
    for row in server.activity.entries():
        print(f"  {row['email']:<22} {row['tool']:<19} ok={row['ok']} rows={row['rows']:<3} "
              f"mailbox={row['reads_mailbox']} args={row['arguments'][:48]}")


if __name__ == "__main__":
    main()
