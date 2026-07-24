import pathlib

import httpx
import respx
from typer.testing import CliRunner

from digikey_cli import render
from digikey_cli.cli import app
from digikey_cli.config import PROD_HOST

runner = CliRunner()
TOKEN_URL = PROD_HOST + "/v1/oauth2/token"


@respx.mock
def test_search_json(monkeypatch, tmp_path):
    monkeypatch.setenv("DIGIKEY_CLIENT_ID", "cid")
    monkeypatch.setenv("DIGIKEY_CLIENT_SECRET", "csec")
    monkeypatch.setattr("digikey_cli.auth.TOKEN_CACHE", tmp_path / "t.json")
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "T", "expires_in": 600}))
    respx.post(PROD_HOST + "/products/v4/search/keyword").mock(
        return_value=httpx.Response(200, json={"ProductsCount": 1, "Products": [{"ManufacturerProductNumber": "X"}]})
    )
    res = runner.invoke(app, ["--json", "search", "resistor", "--limit", "1"])
    assert res.exit_code == 0
    assert '"ProductsCount": 1' in res.stdout


@respx.mock
def test_error_is_structured_json(monkeypatch, tmp_path):
    monkeypatch.setenv("DIGIKEY_CLIENT_ID", "cid")
    monkeypatch.setenv("DIGIKEY_CLIENT_SECRET", "csec")
    monkeypatch.setattr("digikey_cli.auth.TOKEN_CACHE", tmp_path / "t.json")
    respx.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "T", "expires_in": 600}))
    respx.get(PROD_HOST + "/products/v4/search/NOPE/productdetails").mock(
        return_value=httpx.Response(404, json={"detail": "nope"})
    )
    res = runner.invoke(app, ["--json", "product", "NOPE"])
    assert res.exit_code == 1  # 404 -> not-found
    assert '"error"' in res.stdout and '"status": 404' in res.stdout


def test_missing_creds_exit_code(monkeypatch):
    monkeypatch.delenv("DIGIKEY_CLIENT_ID", raising=False)
    monkeypatch.delenv("DIGIKEY_CLIENT_SECRET", raising=False)
    monkeypatch.setattr("digikey_cli.config.DEFAULT_CONFIG", pathlib.Path("/nonexistent/config.toml"))
    res = runner.invoke(app, ["manufacturers"])
    assert res.exit_code == 2


def test_help_lists_commands():
    res = runner.invoke(app, ["--help"])
    assert res.exit_code == 0
    for cmd in ("search", "product", "pricing", "auth"):
        assert cmd in res.stdout


# ───────── audit regressions (codex Track 2) ─────────


def test_json_delete_prompt_does_not_pollute_stdout():
    """typer.confirm() writes its prompt to stdout by default, so
    `--json list delete X` answered "n" emitted a bare English sentence where an
    agent expected JSON. The prompt belongs on stderr like every other human
    line."""
    r = runner.invoke(app, ["--json", "list", "delete", "abc"], input="n\n")
    assert "Delete list" not in r.stdout


def test_untrusted_text_in_a_stderr_warning_is_stripped_of_control_chars():
    """The unresolved-part warning echoes a part number straight from the
    payload. rich passes ANSI through, so a crafted part name could repaint the
    terminal around a destructive prompt."""
    evil = "OK\x1b[2J\x07EVIL"
    assert "\x1b" not in render.safe(evil)
    assert "\x07" not in render.safe(evil)
    assert "EVIL" in render.safe(evil)
