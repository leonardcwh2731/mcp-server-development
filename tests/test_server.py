from __future__ import annotations

import json

from conftest import sign_in

from readonly_mcp import tools
from readonly_mcp.dataset import Dataset, freeze
from readonly_mcp.security import REDACTED, scrub
from readonly_mcp.server import MAX_CELL_CHARS, clip


def rpc(server, token, method, params=None, mid=1):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if mid is not None:
        msg["id"] = mid
    return server.handle_http(headers, json.dumps(msg).encode())


def call(server, token, name, args):
    res = rpc(server, token, "tools/call", {"name": name, "arguments": args})[2]["result"]
    return res["isError"], res["content"][0]["text"]


def test_no_token_gets_401_pointing_at_the_metadata(server):
    status, headers, _ = rpc(server, None, "ping")
    assert status == 401 and "oauth-protected-resource" in headers["WWW-Authenticate"]
    assert rpc(server, "made-up", "ping")[0] == 401


def test_initialize_and_every_tool_is_marked_read_only(server):
    tok = sign_in(server)[1]["access_token"]
    res = rpc(server, tok, "initialize", {"protocolVersion": "1999-01-01"})[2]["result"]
    assert res["protocolVersion"] == "2025-06-18"
    listed = rpc(server, tok, "tools/list")[2]["result"]["tools"]
    assert {t["name"] for t in listed} == {t.name for t in tools.TOOLS}
    assert all(t["annotations"]["readOnlyHint"] for t in listed)
    assert not any(t["annotations"]["destructiveHint"] for t in listed)


def test_notifications_batches_and_unknown_methods(server):
    tok = sign_in(server)[1]["access_token"]
    assert rpc(server, tok, "notifications/initialized", mid=None)[0] == 202
    assert rpc(server, tok, "resources/write")[2]["error"]["code"] == -32601
    batch = [{"jsonrpc": "2.0", "id": i, "method": "ping"} for i in (1, 2)]
    status, _, body = server.handle_http({"Authorization": f"Bearer {tok}"},
                                         json.dumps(batch).encode())
    assert status == 200 and [r["id"] for r in body] == [1, 2]


def test_row_cap_holds_even_when_more_is_asked_for():
    clients = freeze([{"client_id": "c1", "name": "Big Client"}])
    contacts = freeze([{"client_id": "c1", "full_name": f"Person {i}",
                        "work_email": f"p{i}@example.com"} for i in range(500)])
    ctx = tools.ToolContext(Dataset(clients, contacts))
    out = tools.find_contacts(ctx, {"client": "c1", "query": "person", "limit": 10_000})
    assert len(out["contacts"]) == tools.MAX_ROWS == 200 and out["truncated"]


def test_long_cells_are_cut():
    out = clip({"rows": [{"narrative": "x" * (MAX_CELL_CHARS + 50)}]})
    assert out["rows"][0]["narrative"].endswith("chars total]")


def test_secrets_are_scrubbed_from_replies(server):
    fake_key = "sk" + "-fake-" + "0" * 14  # built at runtime so scanners do not flag it
    clean = scrub({"rows": [{"access_token": "abc", "note": f"key {fake_key}"}],
                   "dashboard_token": "d"})
    assert "dashboard_token" not in clean and "access_token" not in clean["rows"][0]
    assert clean["rows"][0]["note"] == f"key {REDACTED}"
    tok = sign_in(server)[1]["access_token"]
    _, text = call(server, tok, "list_clients", {})
    assert "dashboard_token" not in text and "dtok-" not in text


def test_every_call_is_logged_including_failures(server):
    tok = sign_in(server)[1]["access_token"]
    call(server, tok, "outcome_metrics", {"client": "client-1"})
    call(server, tok, "outcome_metrics", {"client": "nobody"})
    call(server, tok, "find_contacts", {"client": "client-1", "query": "x",
                                        "note": "Bearer abcdefghijklmnop"})
    call(server, tok, "search_inbox", {"client": "client-1", "query": "catching"})
    rows = server.activity.entries()
    assert [(r["tool"], r["ok"]) for r in rows] == [
        ("outcome_metrics", 1), ("outcome_metrics", 0), ("find_contacts", 0),
        ("search_inbox", 1)]
    assert all(r["email"] == "operator@example.com" for r in rows)
    assert "abcdefghijklmnop" not in rows[2]["arguments"]
    assert [r["reads_mailbox"] for r in rows] == [0, 0, 0, 1]


def test_outcome_metrics_are_cumulative(server):
    m = json.loads(server.call_tool("o@example.com", "outcome_metrics",
                                    {"client": "Demo Agency B"})["content"][0]["text"])
    assert m["suggested"] >= m["reached_out"] >= m["replied"] >= m["meetings"]


def test_a_write_tool_does_not_exist(server):
    tok = sign_in(server)[1]["access_token"]
    err, text = call(server, tok, "delete_contact", {"id": 1})
    assert err and "Unknown tool" in text
