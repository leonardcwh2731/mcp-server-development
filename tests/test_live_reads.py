"""The inbox tool and third-party lookups: read live, store nothing, keys stay on the server."""

from __future__ import annotations

import json

from readonly_mcp.dataset import SAMPLE_DIR
from readonly_mcp.external import ExternalLookups, FixtureCompanyData
from readonly_mcp.sample import DEMO_PROVIDER_KEY, build_demo_server


def run(server, name, args):
    res = server.call_tool("operator@example.com", name, args)
    return res["isError"], res["content"][0]["text"]


def test_inbox_drops_drafts_and_flags_bulk(server):
    err, text = run(server, "search_inbox", {"client": "client-1", "query": "example"})
    assert not err
    messages = json.loads(text)["messages"]
    assert messages and not any(m["subject"].startswith("Draft") for m in messages)
    assert [m["bulk"] for m in messages if m["subject"].startswith("Invite")] == [True]
    assert all("headers" not in m for m in messages)


def test_inbox_needs_a_connected_mailbox(server):
    err, text = run(server, "search_inbox", {"client": "client-2", "query": "hello"})
    assert err and "not connected" in text


def test_lookup_adds_the_key_and_scrubs_it_from_the_reply(server):
    domain = next(iter(json.loads((SAMPLE_DIR / "lookups.json").read_text())))
    err, text = run(server, "third_party_lookup", {
        "provider": "company_data", "path": "/companies/lookup", "params": {"domain": domain}})
    assert not err and json.loads(text)["result"]["company"]["domain"] == domain
    assert DEMO_PROVIDER_KEY not in text


def test_lookup_refuses_anything_not_on_the_allowlist(server):
    err, text = run(server, "third_party_lookup", {
        "provider": "company_data", "method": "POST", "path": "/companies/lookup"})
    assert err and "not an allowed lookup" in text
    err, text = run(server, "third_party_lookup", {"provider": "mailer", "path": "/send"})
    assert err and "unknown provider" in text


def test_kill_switch_and_missing_key():
    off = build_demo_server(env={"COMPANY_DATA_API_KEY": "k" * 12,
                                 "MCP_EXTERNAL_APIS_DISABLED": "1"})
    assert "switched off" in run(off, "third_party_lookup", {
        "provider": "company_data", "path": "/companies/lookup"})[1]
    lookups = ExternalLookups((FixtureCompanyData({}),), env={})
    try:
        lookups.call("company_data", "GET", "/companies/lookup", {})
    except Exception as exc:  # noqa: BLE001
        assert "not configured" in str(exc)
    else:
        raise AssertionError("expected a refusal")
