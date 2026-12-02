from __future__ import annotations

import urllib.parse

import pytest
from conftest import REDIRECT, VERIFIER, sign_in

from readonly_mcp.oauth import ACCESS_TTL, OAuthError, pkce_challenge, redirect_allowed


def test_full_flow_issues_one_hour_access_and_refresh(server):
    _, tokens = sign_in(server)
    assert tokens["expires_in"] == ACCESS_TTL == 3600 and tokens["refresh_token"]
    assert server.auth.check_access(tokens["access_token"]) == "operator@example.com"


def test_only_claude_or_localhost_redirects_can_register():
    assert redirect_allowed("https://claude.ai/api/mcp/auth_callback")
    assert redirect_allowed("http://localhost:6274/callback")
    assert not redirect_allowed("http://claude.ai/cb")  # not https
    assert not redirect_allowed("https://claude.ai.attacker.example.com/cb")


def test_registration_refuses_a_foreign_redirect(server):
    with pytest.raises(OAuthError) as exc:
        server.auth.register_client({"redirect_uris": ["https://evil.example.com/cb"]})
    assert exc.value.error == "invalid_redirect_uri"


def test_pkce_is_required_and_checked(server):
    auth = server.auth
    cid = auth.register_client({"redirect_uris": [REDIRECT]})["client_id"]
    with pytest.raises(OAuthError):
        auth.start_authorize({"client_id": cid, "response_type": "code",
                              "redirect_uri": REDIRECT})
    with pytest.raises(OAuthError, match="PKCE"):
        sign_in(server, verifier="the-wrong-verifier")


def test_non_allowlisted_google_account_gets_no_code(server):
    with pytest.raises(OAuthError) as exc:
        sign_in(server, google_code="google-code-stranger")
    assert exc.value.status == 403


def test_codes_are_single_use(server):
    auth = server.auth
    cid = auth.register_client({"redirect_uris": [REDIRECT]})["client_id"]
    url = auth.start_authorize({"client_id": cid, "response_type": "code",
                                "redirect_uri": REDIRECT, "code_challenge":
                                pkce_challenge(VERIFIER), "code_challenge_method": "S256"})
    back = auth.finish_google("google-code-operator", url.split("state=")[1])
    code = urllib.parse.parse_qs(urllib.parse.urlparse(back).query)["code"][0]
    form = {"grant_type": "authorization_code", "code": code, "client_id": cid,
            "code_verifier": VERIFIER}
    auth.exchange(form)
    with pytest.raises(OAuthError):
        auth.exchange(form)


def test_access_token_expires_after_an_hour(server, clock):
    _, tokens = sign_in(server)
    clock.advance(ACCESS_TTL + 1)
    assert server.auth.check_access(tokens["access_token"]) is None


def test_refresh_rotates_and_reuse_revokes_the_family(server):
    cid, first = sign_in(server)
    second = server.auth.exchange({"grant_type": "refresh_token",
                                   "refresh_token": first["refresh_token"], "client_id": cid})
    assert server.auth.check_access(second["access_token"]) == "operator@example.com"
    with pytest.raises(OAuthError):  # the old refresh token was replayed: treat it as leaked
        server.auth.exchange({"grant_type": "refresh_token",
                              "refresh_token": first["refresh_token"], "client_id": cid})
    assert server.auth.check_access(second["access_token"]) is None


def test_only_hashes_are_stored(server):
    _, tokens = sign_in(server)
    stored = " ".join(str(v) for v in server.auth.stored_values())
    assert tokens["access_token"] not in stored and tokens["refresh_token"] not in stored


def test_kill_switch_revokes_everything(server):
    _, tokens = sign_in(server)
    assert server.auth.revoke_all() >= 2
    assert server.auth.check_access(tokens["access_token"]) is None


def test_removing_someone_from_the_allowlist_cuts_live_tokens(server):
    _, tokens = sign_in(server)
    server.auth.allowlist = frozenset()
    assert server.auth.check_access(tokens["access_token"]) is None
