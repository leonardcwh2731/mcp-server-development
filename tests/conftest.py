from __future__ import annotations

import pytest

from readonly_mcp.oauth import pkce_challenge
from readonly_mcp.sample import build_demo_server


class FakeClock:
    def __init__(self, start: float = 1_780_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


VERIFIER = "a-pkce-verifier-that-is-long-enough-for-the-test-0001"
REDIRECT = "https://claude.ai/api/mcp/auth_callback"


def sign_in(server, google_code="google-code-operator", verifier=VERIFIER):
    """Run the whole claude.ai connector flow. Returns (client_id, token reply)."""
    auth = server.auth
    client_id = auth.register_client({"redirect_uris": [REDIRECT]})["client_id"]
    google_url = auth.start_authorize({
        "client_id": client_id, "response_type": "code", "redirect_uri": REDIRECT,
        "state": "claude-state", "code_challenge": pkce_challenge(VERIFIER),
        "code_challenge_method": "S256"})
    pending = google_url.split("state=")[1]
    back = auth.finish_google(google_code, pending)
    code = back.split("code=")[1].split("&")[0]
    tokens = auth.exchange({"grant_type": "authorization_code", "code": code,
                            "client_id": client_id, "code_verifier": verifier})
    return client_id, tokens


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Real adapters must never reach the network in tests."""
    import urllib.request

    def _blocked(*_a, **_k):
        raise AssertionError("network call attempted in a test")

    monkeypatch.setattr(urllib.request, "urlopen", _blocked)


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def server(clock):
    return build_demo_server(clock=clock)
