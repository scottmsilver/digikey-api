"""OAuth 2.0 for DigiKey — both flows, with an on-disk token cache.

* **2-legged (client credentials)** — app-only access for Product Information
  and reference endpoints. No user login.
* **3-legged (authorization code)** — account access (quotes / MyLists). Uses
  the static Firebase relay (``oauth-cli-relay.web.app``) to bounce the OAuth
  ``code`` to a local loopback server; the token exchange happens here, so the
  client secret never leaves this machine.

Tokens are cached in ``~/.config/digikey/token.json`` (chmod 600), keyed per
environment and app: ``{ "<env>": {"cc_<hash of client id>": {...}, "user": {...}} }``.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sys
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx

from .config import Settings

TOKEN_CACHE = Path.home() / ".config" / "digikey" / "token.json"


class AuthError(Exception):
    """Raised when a token cannot be obtained or a login is required."""


def summarize_error(r: httpx.Response) -> str:
    """One-line gist of an error body, shared by the auth and API paths.

    DigiKey wraps its message in an envelope carrying a RequestId and, on
    account endpoints, potentially account detail. Lift just the human sentence
    (``ErrorDetails``, ``detail``, ...); fall back to a truncated body when the
    shape is unfamiliar, so useful OAuth codes like ``invalid_client`` survive.
    """
    try:
        body = r.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        for key in ("ErrorDetails", "detail", "ErrorMessage", "error_description", "title", "error", "Error"):
            v = body.get(key)
            if isinstance(v, str) and v.strip():
                return " ".join(v.split())[:200]
    return r.text[:200]


# ───────── cache helpers ─────────
def _read_cache(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    # Be liberal: a corrupt or wrong-shaped cache (list/str/etc.) is treated as
    # empty rather than crashing later on attribute/key access.
    return data if isinstance(data, dict) else {}


def _write_cache(path: Path, data: dict) -> None:
    # Write to a temp file created 0600 *before* any bytes land, then atomically
    # rename into place — so the token cache is never briefly world-readable and
    # a crash mid-write can't leave a truncated/partial file.
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


# ───────── 2-legged ─────────
def _cc_key(settings: Settings) -> str:
    """Cache slot for an app-only token. Keyed by client id (hashed, so the id
    never lands in the file) because a token issued to one app is rejected when
    replayed with another app's X-DIGIKEY-Client-Id — and the resulting 401
    reads as "bad credentials" when the new credentials are in fact correct."""
    return "cc_" + hashlib.sha256(settings.client_id.encode()).hexdigest()[:16]


def get_client_credentials_token(settings: Settings, cache_path: Path | None = None, now=time.time) -> str:
    """Return a cached app-only access token, fetching a new one when needed."""
    cache_path = cache_path or TOKEN_CACHE
    cache = _read_cache(cache_path)
    env = cache.get(settings.env, {})
    cc = env.get(_cc_key(settings))
    if cc and cc.get("expires_at", 0) > now() + 60:
        return cc["access_token"]

    resp = httpx.post(
        settings.token_url,
        data={
            "client_id": settings.client_id,
            "client_secret": settings.client_secret,
            "grant_type": "client_credentials",
        },
        timeout=30,
    )
    if resp.status_code != 200:
        raise AuthError(f"client_credentials token failed ({resp.status_code}): {summarize_error(resp)}")
    tok = resp.json()
    env[_cc_key(settings)] = {
        "access_token": tok["access_token"],
        "expires_at": now() + tok.get("expires_in", 600),
    }
    cache[settings.env] = env
    _write_cache(cache_path, cache)
    return tok["access_token"]


# ───────── 3-legged ─────────
def make_state(port: int, nonce: str) -> str:
    return f"{port}:{nonce}"


def parse_state(state: str) -> tuple[int, str]:
    port, _, nonce = state.partition(":")
    return int(port), nonce


def build_authorize_url(settings: Settings, state: str) -> str:
    q = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": settings.client_id,
            "redirect_uri": settings.redirect_uri,
            "state": state,
        }
    )
    return f"{settings.api_host}/v1/oauth2/authorize?{q}"


def exchange_code(settings: Settings, code: str) -> dict:
    r = httpx.post(
        settings.token_url,
        data={
            "code": code,
            "client_id": settings.client_id,
            "client_secret": settings.client_secret,
            "redirect_uri": settings.redirect_uri,
            "grant_type": "authorization_code",
        },
        timeout=30,
    )
    if r.status_code != 200:
        raise AuthError(f"code exchange failed ({r.status_code}): {summarize_error(r)}")
    return r.json()


def _store_user(cache_path: Path, env: str, tok: dict, now) -> None:
    cache = _read_cache(cache_path)
    e = cache.get(env, {})
    prev = e.get("user", {})
    e["user"] = {
        "refresh_token": tok.get("refresh_token") or prev.get("refresh_token"),
        "access_token": tok["access_token"],
        "expires_at": now() + tok.get("expires_in", 1800),
    }
    cache[env] = e
    _write_cache(cache_path, cache)


def get_user_token(settings: Settings, cache_path: Path | None = None, now=time.time) -> str:
    """Return a fresh 3-legged access token, refreshing if expired.

    Raises :class:`AuthError` telling the caller to run ``digikey auth login``
    when no account login is cached.
    """
    cache_path = cache_path or TOKEN_CACHE
    cache = _read_cache(cache_path)
    user = cache.get(settings.env, {}).get("user")
    if not user or not user.get("refresh_token"):
        raise AuthError("no account login found — run `digikey auth login`")
    if user.get("expires_at", 0) > now() + 60:
        return user["access_token"]

    r = httpx.post(
        settings.token_url,
        data={
            "refresh_token": user["refresh_token"],
            "client_id": settings.client_id,
            "client_secret": settings.client_secret,
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    if r.status_code != 200:
        raise AuthError(f"refresh failed ({r.status_code}) — run `digikey auth login`")
    tok = r.json()
    tok.setdefault("refresh_token", user["refresh_token"])
    _store_user(cache_path, settings.env, tok, now)
    return tok["access_token"]


class _Catch(BaseHTTPRequestHandler):
    code: str | None = None
    state: str | None = None

    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/callback":
            self.send_response(404)
            self.end_headers()
            return
        q = urllib.parse.parse_qs(parsed.query)
        _Catch.code = (q.get("code") or [None])[0]
        _Catch.state = (q.get("state") or [None])[0]
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<h2>DigiKey login complete. You can close this tab.</h2>")

    def log_message(self, *a):  # silence default logging
        pass


def login(
    settings: Settings,
    manual: bool = False,
    open_browser=webbrowser.open,
    cache_path: Path | None = None,
    now=time.time,
) -> None:
    """Run the 3-legged login and store the refresh token."""
    cache_path = cache_path or TOKEN_CACHE
    nonce = secrets.token_urlsafe(16)
    state = make_state(settings.callback_port, nonce)
    url = build_authorize_url(settings, state)

    if manual:
        print(f"Open this URL, authorize, then paste the full redirected URL (or the code):\n{url}")
        pasted = input("> ").strip()
        code = pasted
        if "code=" in pasted:
            qs = urllib.parse.urlparse(pasted).query or pasted.split("?", 1)[-1]
            parsed = urllib.parse.parse_qs(qs)
            code = (parsed.get("code") or [pasted])[0]
            returned_state = (parsed.get("state") or [None])[0]
            # A full redirect URL carries state — verify the nonce (CSRF / account
            # confusion protection). A bare pasted code cannot be verified.
            if returned_state is not None and returned_state != state:
                raise AuthError("state mismatch — possible CSRF, aborting")
        else:
            print(
                "warning: pasted a bare code with no state — CSRF nonce could not be "
                "verified; only do this with a code you just generated yourself.",
                file=sys.stderr,
            )
    else:
        _Catch.code = _Catch.state = None
        srv = HTTPServer(("127.0.0.1", settings.callback_port), _Catch)
        open_browser(url)
        print(f"Waiting for DigiKey login on http://127.0.0.1:{settings.callback_port} ...")
        while _Catch.code is None:
            srv.handle_request()
        if _Catch.state != state:
            raise AuthError("state mismatch — possible CSRF, aborting")
        code = _Catch.code

    tok = exchange_code(settings, code)
    _store_user(cache_path, settings.env, tok, now)
    print("Login stored.")


def logout(settings: Settings, cache_path: Path | None = None) -> None:
    cache_path = cache_path or TOKEN_CACHE
    cache = _read_cache(cache_path)
    if settings.env in cache:
        cache[settings.env].pop("user", None)
        _write_cache(cache_path, cache)
