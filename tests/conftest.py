import pytest

from digikey_cli.config import PROD_HOST, Settings


def pytest_collection_modifyitems(config, items):
    """Skip @pytest.mark.live tests unless the run explicitly selects them (-m live)."""
    if "live" in (config.getoption("markexpr") or ""):
        return
    skip_live = pytest.mark.skip(reason="live test — run with `pytest -m live`")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)


def make_settings(**over) -> Settings:
    base = dict(
        client_id="cid",
        client_secret="csec",
        env="production",
        api_host=PROD_HOST,
        token_url=PROD_HOST + "/v1/oauth2/token",
        redirect_uri="https://oauth-cli-relay.web.app/callback",
        callback_port=8139,
        locale_site="US",
        locale_language="en",
        locale_currency="USD",
    )
    base.update(over)
    return Settings(**base)
