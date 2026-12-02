"""Real adapters are checked for request shape with a fake opener. No network."""

from __future__ import annotations

import io
import json
import urllib.parse

from readonly_mcp.adapters import gmail, google_oauth, serper


class FakeOpener:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        status, body = self.replies.pop(0)
        resp = io.BytesIO(json.dumps(body).encode())
        resp.status = status
        return resp


def test_google_sign_in_accepts_only_verified_emails(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "csec")
    ok = FakeOpener((200, {"access_token": "t"}),
                    (200, {"email": "op@example.com", "email_verified": True}))
    g = google_oauth.GoogleSignIn(opener=ok)
    assert g.verified_email("code", "https://x/cb") == "op@example.com"
    assert "scope=openid+email" in g.authorize_url("s", "https://x/cb")
    unverified = FakeOpener((200, {"access_token": "t"}),
                            (200, {"email": "op@example.com", "email_verified": False}))
    assert google_oauth.GoogleSignIn(opener=unverified).verified_email("c", "r") is None


def test_gmail_search_excludes_drafts_and_reads_metadata_only():
    opener = FakeOpener(
        (200, {"messages": [{"id": "m1"}]}),
        (200, {"snippet": "hi", "labelIds": ["INBOX"], "payload": {"headers": [
            {"name": "From", "value": "a@example.com"},
            {"name": "To", "value": "b@example.com, c@example.com"},
            {"name": "Subject", "value": "Hello"}]}}))
    box = gmail.GmailMailbox(lambda _cid: "tok", opener=opener)
    out = box.search("client-1", "from:a@example.com", 5)
    q = urllib.parse.parse_qs(urllib.parse.urlparse(opener.requests[0].full_url).query)
    assert q["q"] == ["from:a@example.com -in:drafts"]
    assert "format=metadata" in opener.requests[1].full_url
    assert out[0]["to"] == ["b@example.com", "c@example.com"] and out[0]["subject"] == "Hello"


def test_serper_sends_key_as_header_only():
    opener = FakeOpener((200, {"organic": []}))
    serper.SerperLookup(opener=opener).call("POST", "/search", {"q": "acme"}, "server-key")
    req = opener.requests[0]
    assert req.full_url == "https://google.serper.dev/search"
    assert req.headers["X-api-key"] == "server-key"
    assert "server-key" not in req.data.decode()
