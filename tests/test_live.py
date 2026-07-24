"""Opt-in live smoke tests against the real DigiKey API.

Run explicitly (they need real credentials in ~/.config/digikey/config.toml or
env) — they are deselected from the default suite:

    pytest -m live tests/test_live.py -v
"""

import pytest

from digikey_cli import products
from digikey_cli.client import DigiKeyClient
from digikey_cli.config import ConfigError, load_settings

pytestmark = pytest.mark.live


def _client():
    try:
        return DigiKeyClient(load_settings())
    except ConfigError as e:
        pytest.skip(str(e))


def test_live_keyword_search():
    resp = products.keyword_search(_client(), "10k 0603 resistor", limit=2)
    assert "Products" in resp and resp.get("ProductsCount", 0) > 0


def test_live_manufacturers():
    resp = products.manufacturers(_client())
    assert "Manufacturers" in resp and len(resp["Manufacturers"]) > 0
