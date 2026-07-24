"""Error text is upstream-controlled. It must be summarised, not echoed raw,
and it must never be interpreted as rich markup on its way to stderr.
"""

import httpx
import pytest
import respx
from conftest import make_settings
from typer.testing import CliRunner

from digikey_cli.cli import app
from digikey_cli.client import ApiError, DigiKeyClient
from digikey_cli.config import PROD_HOST

runner = CliRunner()
TOKEN_URL = PROD_HOST + "/v1/oauth2/token"


def _client():
    return DigiKeyClient(make_settings(), token_provider=lambda: "TOK")


@respx.mock
def test_generic_error_reports_detail_not_raw_body():
    """DigiKey 400s are verbose JSON blobs. The agent-facing message should be
    the `detail` sentence, not 200 characters of envelope."""
    body = {
        "type": "https://tools.ietf.org/html/rfc7231#section-6.5.1",
        "title": "Bad Request",
        "status": 400,
        "detail": "'Limit' must be less than or equal to '50'.",
        "correlationId": "db812531-a4a9-4664-a214-000000000000",
    }
    respx.get(PROD_HOST + "/x").mock(return_value=httpx.Response(400, json=body))
    with pytest.raises(ApiError) as e:
        _client().get("/x")
    msg = str(e.value)
    assert "'Limit' must be less than or equal to '50'." in msg
    assert "correlationId" not in msg
    assert "tools.ietf.org" not in msg


@respx.mock
def test_non_json_error_body_is_still_truncated():
    respx.get(PROD_HOST + "/x").mock(return_value=httpx.Response(500, text="E" * 5000))
    with pytest.raises(ApiError) as e:
        _client().get("/x")
    assert len(str(e.value)) < 300


@respx.mock
def test_error_body_markup_is_not_interpreted_on_stderr(monkeypatch, tmp_path):
    monkeypatch.setenv("DIGIKEY_CLIENT_ID", "cid")
    monkeypatch.setenv("DIGIKEY_CLIENT_SECRET", "csec")
    monkeypatch.setattr("digikey_cli.auth.TOKEN_CACHE", tmp_path / "t.json")
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "T", "expires_in": 600}))
    respx.get(PROD_HOST + "/products/v4/search/X/productdetails").mock(
        return_value=httpx.Response(400, json={"detail": "bad [bold red]INPUT[/bold red]"})
    )
    res = runner.invoke(app, ["product", "X"])
    assert res.exit_code == 3
    assert "[bold red]INPUT[/bold red]" in res.output


def test_limit_above_api_max_is_rejected_locally(monkeypatch, tmp_path):
    """DigiKey caps Limit at 50; catching it here gives the caller a usable
    message instead of a 400 round-trip. No HTTP call should be made."""
    monkeypatch.setenv("DIGIKEY_CLIENT_ID", "cid")
    monkeypatch.setenv("DIGIKEY_CLIENT_SECRET", "csec")
    monkeypatch.setattr("digikey_cli.auth.TOKEN_CACHE", tmp_path / "t.json")
    with respx.mock:  # any unexpected request raises
        res = runner.invoke(app, ["--json", "search", "resistor", "--limit", "100"])
    assert res.exit_code == 1
    assert '"status": null' in res.stdout
    assert "50" in res.stdout


def test_limit_below_one_is_rejected_locally(monkeypatch, tmp_path):
    monkeypatch.setenv("DIGIKEY_CLIENT_ID", "cid")
    monkeypatch.setenv("DIGIKEY_CLIENT_SECRET", "csec")
    monkeypatch.setattr("digikey_cli.auth.TOKEN_CACHE", tmp_path / "t.json")
    with respx.mock:
        res = runner.invoke(app, ["--json", "search", "resistor", "--limit", "0"])
    assert res.exit_code == 1


# ───────── the auth sub-app bypassed every one of these guarantees ─────────


@pytest.fixture
def no_credentials(tmp_path, monkeypatch):
    """Point the CLI at an empty config. DEFAULT_CONFIG is a module constant
    built from Path.home() at import time, so patching $HOME does nothing —
    a test that tries it finds the developer's real credentials and launches a
    live OAuth flow."""
    monkeypatch.delenv("DIGIKEY_CLIENT_ID", raising=False)
    monkeypatch.delenv("DIGIKEY_CLIENT_SECRET", raising=False)
    monkeypatch.setattr("digikey_cli.config.DEFAULT_CONFIG", tmp_path / "absent.toml")


@pytest.mark.parametrize("cmd", [["auth", "status"], ["auth", "login"], ["auth", "logout"]])
def test_auth_commands_fail_loudly_when_credentials_are_missing(cmd, no_credentials):
    """load_settings() sat outside the try, so a missing config.toml produced a
    raw Python traceback AND exit code 0 — an agent reads that as success."""
    res = runner.invoke(app, cmd)
    assert res.exit_code == 2, f"{cmd} exited {res.exit_code}"
    assert "Traceback" not in res.output


def test_json_auth_failure_still_emits_the_error_contract(no_credentials):
    """--json promises {"error": ..., "status": ...} on every failure. The auth
    commands printed a human line and nothing parseable."""
    import json as _json

    res = runner.invoke(app, ["--json", "auth", "status"])
    assert res.exit_code == 2
    assert "error" in _json.loads(res.stdout)


def test_auth_error_text_is_not_interpreted_as_rich_markup(tmp_path, monkeypatch):
    """auth login printed f"[red]{e}[/red]" — upstream OAuth error text landed
    inside markup mode, where brackets restyle and ANSI passes straight to the
    terminal. Every other path in the CLI already guards this."""
    from digikey_cli import auth as _a

    cfg = tmp_path / "config.toml"
    cfg.write_text('client_id = "cid"\nclient_secret = "csec"\n')
    monkeypatch.delenv("DIGIKEY_CLIENT_ID", raising=False)
    monkeypatch.delenv("DIGIKEY_CLIENT_SECRET", raising=False)
    monkeypatch.setattr("digikey_cli.config.DEFAULT_CONFIG", cfg)

    def boom(*a, **k):
        raise _a.AuthError("code exchange failed (400): [bold red]evil\x1b[2Jwipe")

    monkeypatch.setattr(_a, "login", boom)
    res = runner.invoke(app, ["auth", "login"])
    assert res.exit_code == 2
    assert "\x1b[2J" not in res.output
    assert "evil" in res.output
