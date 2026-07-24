import pytest

from digikey_cli.config import PROD_HOST, SANDBOX_HOST, ConfigError, load_settings


def _write(tmp_path, body):
    p = tmp_path / "config.toml"
    p.write_text(body)
    return p


def test_loads_from_file(tmp_path, monkeypatch):
    monkeypatch.delenv("DIGIKEY_CLIENT_ID", raising=False)
    monkeypatch.delenv("DIGIKEY_CLIENT_SECRET", raising=False)
    p = _write(tmp_path, 'client_id = "abc"\nclient_secret = "xyz"\n')
    s = load_settings(config_path=p)
    assert s.client_id == "abc" and s.client_secret == "xyz"
    assert s.env == "production" and s.api_host == PROD_HOST
    assert s.token_url == PROD_HOST + "/v1/oauth2/token"
    assert s.redirect_uri == "https://oauth-cli-relay.web.app/callback"


def test_sandbox_switch(tmp_path, monkeypatch):
    monkeypatch.delenv("DIGIKEY_CLIENT_ID", raising=False)
    monkeypatch.delenv("DIGIKEY_CLIENT_SECRET", raising=False)
    p = _write(tmp_path, 'client_id = "a"\nclient_secret = "b"\n')
    s = load_settings(sandbox=True, config_path=p)
    assert s.env == "sandbox" and s.api_host == SANDBOX_HOST


def test_env_overrides_file(tmp_path, monkeypatch):
    p = _write(tmp_path, 'client_id = "file"\nclient_secret = "file"\n')
    monkeypatch.setenv("DIGIKEY_CLIENT_ID", "envid")
    monkeypatch.setenv("DIGIKEY_CLIENT_SECRET", "envsec")
    s = load_settings(config_path=p)
    assert s.client_id == "envid" and s.client_secret == "envsec"


def test_missing_creds_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("DIGIKEY_CLIENT_ID", raising=False)
    monkeypatch.delenv("DIGIKEY_CLIENT_SECRET", raising=False)
    p = _write(tmp_path, 'client_id = ""\n')
    with pytest.raises(ConfigError):
        load_settings(config_path=p)
