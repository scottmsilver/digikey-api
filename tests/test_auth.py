import json
import time

import httpx
import pytest
import respx
from conftest import make_settings

from digikey_cli.auth import (
    AuthError,
    _cc_key,
    build_authorize_url,
    exchange_code,
    get_client_credentials_token,
    get_user_token,
    make_state,
    parse_state,
)
from digikey_cli.config import PROD_HOST

TOKEN_URL = PROD_HOST + "/v1/oauth2/token"


@respx.mock
def test_fetches_and_caches(tmp_path):
    cache = tmp_path / "token.json"
    route = respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "TOK1", "expires_in": 600})
    )
    assert get_client_credentials_token(make_settings(), cache_path=cache) == "TOK1"
    assert get_client_credentials_token(make_settings(), cache_path=cache) == "TOK1"
    assert route.call_count == 1  # second call served from cache


@respx.mock
def test_refetches_when_expired(tmp_path):
    cache = tmp_path / "token.json"
    s = make_settings()
    # Real cache key, so this exercises expiry rather than a key miss.
    cache.write_text(json.dumps({"production": {_cc_key(s): {"access_token": "OLD", "expires_at": time.time() - 1}}}))
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "NEW", "expires_in": 600}))
    assert get_client_credentials_token(s, cache_path=cache) == "NEW"


@respx.mock
def test_unexpired_cached_token_is_reused_without_refetch(tmp_path):
    cache = tmp_path / "token.json"
    s = make_settings()
    cache.write_text(
        json.dumps({"production": {_cc_key(s): {"access_token": "KEEP", "expires_at": time.time() + 999}}})
    )
    route = respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "NEW", "expires_in": 600})
    )
    assert get_client_credentials_token(s, cache_path=cache) == "KEEP"
    assert route.call_count == 0


def test_state_roundtrip():
    assert parse_state(make_state(8139, "abc123")) == (8139, "abc123")


def test_authorize_url_has_params():
    u = build_authorize_url(make_settings(), "8139:n")
    assert "response_type=code" in u and "client_id=cid" in u
    assert "redirect_uri=https%3A%2F%2Foauth-cli-relay.web.app%2Fcallback" in u


@respx.mock
def test_exchange_code():
    respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "A", "refresh_token": "R", "expires_in": 1800})
    )
    assert exchange_code(make_settings(), "thecode")["refresh_token"] == "R"


@respx.mock
def test_user_token_refreshes(tmp_path):
    cache = tmp_path / "t.json"
    cache.write_text(
        json.dumps(
            {"production": {"user": {"refresh_token": "R", "access_token": "OLD", "expires_at": time.time() - 1}}}
        )
    )
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "FRESH", "expires_in": 1800}))
    assert get_user_token(make_settings(), cache_path=cache) == "FRESH"


def test_user_token_no_login_raises(tmp_path):
    with pytest.raises(AuthError):
        get_user_token(make_settings(), cache_path=tmp_path / "none.json")


def test_token_cache_written_0600(tmp_path):
    from digikey_cli.auth import _write_cache

    cache = tmp_path / "token.json"
    _write_cache(cache, {"production": {_cc_key(make_settings()): {"access_token": "T", "expires_at": 1}}})
    assert (cache.stat().st_mode & 0o777) == 0o600


def test_read_cache_ignores_wrong_shape(tmp_path):
    from digikey_cli.auth import _read_cache

    p = tmp_path / "token.json"
    p.write_text('["not", "a", "dict"]')
    assert _read_cache(p) == {}


@respx.mock
def test_manual_login_rejects_bad_state(tmp_path, monkeypatch):
    from digikey_cli.auth import login

    cache = tmp_path / "t.json"
    # Paste a redirect URL whose state does not match the generated nonce.
    monkeypatch.setattr("builtins.input", lambda *_: "https://x/callback?code=C&state=8139:WRONGNONCE")
    with pytest.raises(AuthError):
        login(make_settings(), manual=True, cache_path=cache)


@respx.mock
def test_cache_is_keyed_by_client_id(tmp_path):
    """Swapping credentials must not reuse the previous app's token: the reuse
    sends a valid bearer with a mismatched X-DIGIKEY-Client-Id and DigiKey
    answers 401 'authentication failed', blaming credentials that are fine."""
    cache = tmp_path / "token.json"
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "TOK_A", "expires_in": 600}))
    a = make_settings()
    a.client_id = "app_a"
    assert get_client_credentials_token(a, cache_path=cache) == "TOK_A"

    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "TOK_B", "expires_in": 600}))
    b = make_settings()
    b.client_id = "app_b"
    assert get_client_credentials_token(b, cache_path=cache) == "TOK_B"

    # ...and app_a's entry survives, still usable without a refetch.
    assert get_client_credentials_token(a, cache_path=cache) == "TOK_A"
