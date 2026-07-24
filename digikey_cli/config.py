"""Configuration loading: credentials, host selection, locale.

Credentials come from ``~/.config/digikey/config.toml`` or the environment
(``DIGIKEY_CLIENT_ID`` / ``DIGIKEY_CLIENT_SECRET``); the environment wins.
Nothing is ever hardcoded.
"""

from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

PROD_HOST = "https://api.digikey.com"
SANDBOX_HOST = "https://sandbox-api.digikey.com"
# The storefront, not an API host: MyLists pages live here and there is no
# ordering API, so buying is a handoff to this URL.
WEB_HOST = "https://www.digikey.com"
DEFAULT_REDIRECT = "https://oauth-cli-relay.web.app/callback"
DEFAULT_CONFIG = Path.home() / ".config" / "digikey" / "config.toml"


class ConfigError(Exception):
    """Raised when required configuration (credentials) is missing or invalid."""


@dataclass
class Settings:
    client_id: str
    client_secret: str
    env: str  # "production" | "sandbox"
    api_host: str
    token_url: str
    redirect_uri: str
    callback_port: int
    locale_site: str
    locale_language: str
    locale_currency: str


def load_settings(sandbox: bool = False, config_path: Path | None = None) -> Settings:
    """Build a :class:`Settings` from the config file plus environment overrides.

    ``sandbox=True`` (or ``environment = "sandbox"`` in the file) selects the
    DigiKey sandbox host. Raises :class:`ConfigError` when credentials are absent.
    """
    path = config_path or DEFAULT_CONFIG
    data: dict = {}
    if path.exists():
        with open(path, "rb") as f:
            data = tomllib.load(f)
        # Nudge (stderr only, never stdout) if the secrets file is readable by
        # group/other — it should be chmod 600.
        if (path.stat().st_mode & 0o077) and data.get("client_secret"):
            print(f"warning: {path} is group/other-readable; run `chmod 600 {path}`.", file=sys.stderr)

    cid = os.environ.get("DIGIKEY_CLIENT_ID") or data.get("client_id", "")
    csec = os.environ.get("DIGIKEY_CLIENT_SECRET") or data.get("client_secret", "")
    if not cid or not csec:
        raise ConfigError(
            "Missing DigiKey credentials. Set DIGIKEY_CLIENT_ID / DIGIKEY_CLIENT_SECRET "
            f"or add client_id / client_secret to {path}."
        )

    env = "sandbox" if (sandbox or data.get("environment") == "sandbox") else "production"
    host = SANDBOX_HOST if env == "sandbox" else PROD_HOST
    return Settings(
        client_id=cid,
        client_secret=csec,
        env=env,
        api_host=host,
        token_url=f"{host}/v1/oauth2/token",
        redirect_uri=data.get("redirect_uri", DEFAULT_REDIRECT),
        callback_port=int(data.get("callback_port", 8139)),
        locale_site=data.get("locale_site", "US"),
        locale_language=data.get("locale_language", "en"),
        locale_currency=data.get("locale_currency", "USD"),
    )
