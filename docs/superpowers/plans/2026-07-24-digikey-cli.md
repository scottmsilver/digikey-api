# DigiKey CLI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Python `digikey` CLI for DigiKey product search, details, pricing, reference data (categories/manufacturers/media/substitutions), and 3-legged account auth, with human tables by default and `--json` everywhere.

**Architecture:** Thin `typer` CLI delegating to focused modules — `config` (creds/host), `auth` (2- and 3-legged OAuth with on-disk token cache), `client` (httpx wrapper: headers, refresh-on-401, error mapping), `products` (endpoint wrappers), `render` (tables vs json). 3-legged login uses the deployed `oauth-cli-relay.web.app` Firebase relay to bounce the OAuth code to a local loopback server; the CLI does the token exchange itself.

**Tech Stack:** Python 3.11+, `typer`, `httpx`, `rich`, stdlib `tomllib`/`http.server`/`ssl`(none)/`webbrowser`. Tests: `pytest`, `respx` (httpx mock).

## Global Constraints

- Python **3.11+** (uses stdlib `tomllib`).
- **No secret hardcoded.** Credentials from `~/.config/digikey/config.toml` (already created, chmod 600) or env `DIGIKEY_CLIENT_ID`/`DIGIKEY_CLIENT_SECRET`; env wins.
- Hosts: prod `https://api.digikey.com`, sandbox `https://sandbox-api.digikey.com`. **Prod default**, `--sandbox` switches. Token endpoint host follows the selected env.
- Required headers on every API call: `Authorization: Bearer <tok>`, `X-DIGIKEY-Client-Id: <cid>`, plus locale `X-DIGIKEY-Locale-Site: US`, `-Language: en`, `-Currency: USD` (overridable via config).
- Registered redirect URI: `https://oauth-cli-relay.web.app/callback`. Default loopback port 8139. `state = "<port>:<nonce>"`.
- Token lifetimes: 2-legged ~600s, 3-legged access ~30m, refresh never expires. Refresh access token when <60s remain.
- `--json` prints raw API JSON to **stdout**; all logs/errors to **stderr**.
- Exit codes: 0 ok, 1 usage/not-found, 2 auth, 3 api/network.
- **Do NOT `git commit`** during execution — user gates commits behind a password. Leave changes staged/unstaged; the human commits.
- **Primary consumer is an AI agent (e.g. Claude), not only a human.** Therefore:
  - Every command's docstring (its `--help`) must state: what it does, the exact inputs it needs, and **what it returns** — the top-level JSON keys / table columns the agent will get back. Include a one-line example invocation.
  - The top-level `digikey --help` must summarize the whole capability surface and the auth model (which commands need `auth login` vs. work with app credentials alone), so an agent reading only `--help` knows what the tool can give.
  - Errors are **structured and stable**: in `--json` mode, failures print `{"error": <msg>, "status": <http-or-null>}` as JSON to **stdout** (so an agent parsing stdout gets it) AND a human line to stderr; exit codes stay 0/1/2/3. In table mode, just the stderr line.
  - Every successful `--json` response is the raw DigiKey payload, unwrapped and stable, so agents can depend on the shape.

**Package layout:**
```
digikey-api/
  pyproject.toml
  digikey_cli/
    __init__.py   config.py   auth.py   client.py   products.py   render.py   cli.py
  tests/
    conftest.py  test_config.py  test_auth.py  test_client.py  test_products.py  test_render.py  test_live.py
```

---

### Task 1: Package scaffold + config

**Files:**
- Create: `pyproject.toml`, `digikey_cli/__init__.py`, `digikey_cli/config.py`
- Test: `tests/test_config.py`, `tests/conftest.py`

**Interfaces:**
- Produces:
  - `class Settings` (dataclass): `client_id: str`, `client_secret: str`, `env: str` (`"production"|"sandbox"`), `api_host: str`, `token_url: str`, `redirect_uri: str`, `callback_port: int`, `locale_site: str`, `locale_language: str`, `locale_currency: str`.
  - `load_settings(sandbox: bool = False, config_path: Path | None = None) -> Settings` — reads TOML then applies env overrides; raises `ConfigError` (subclass of `Exception`) with a clear message if `client_id`/`client_secret` missing.
  - `PROD_HOST = "https://api.digikey.com"`, `SANDBOX_HOST = "https://sandbox-api.digikey.com"`.
  - `token_url` = `<host>/v1/oauth2/token`.

- [ ] **Step 1: Write `pyproject.toml`**

```toml
[project]
name = "digikey-cli"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["typer>=0.12", "httpx>=0.27", "rich>=13"]

[project.optional-dependencies]
dev = ["pytest>=8", "respx>=0.21", "pytest-asyncio>=0.23"]

[project.scripts]
digikey = "digikey_cli.cli:app"

[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[tool.setuptools.packages.find]
include = ["digikey_cli*"]
```

- [ ] **Step 2: Write the failing test** — `tests/test_config.py`

```python
import os
from pathlib import Path
import pytest
from digikey_cli.config import load_settings, ConfigError, PROD_HOST, SANDBOX_HOST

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

def test_sandbox_switch(tmp_path):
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
```

- [ ] **Step 3: Run test to verify it fails** — `pytest tests/test_config.py -v` → FAIL (module not found).

- [ ] **Step 4: Implement `digikey_cli/config.py`**

```python
from __future__ import annotations
import os, tomllib
from dataclasses import dataclass
from pathlib import Path

PROD_HOST = "https://api.digikey.com"
SANDBOX_HOST = "https://sandbox-api.digikey.com"
DEFAULT_REDIRECT = "https://oauth-cli-relay.web.app/callback"
DEFAULT_CONFIG = Path.home() / ".config" / "digikey" / "config.toml"

class ConfigError(Exception):
    pass

@dataclass
class Settings:
    client_id: str
    client_secret: str
    env: str
    api_host: str
    token_url: str
    redirect_uri: str
    callback_port: int
    locale_site: str
    locale_language: str
    locale_currency: str

def load_settings(sandbox: bool = False, config_path: Path | None = None) -> Settings:
    path = config_path or DEFAULT_CONFIG
    data: dict = {}
    if path.exists():
        with open(path, "rb") as f:
            data = tomllib.load(f)
    cid = os.environ.get("DIGIKEY_CLIENT_ID") or data.get("client_id", "")
    csec = os.environ.get("DIGIKEY_CLIENT_SECRET") or data.get("client_secret", "")
    if not cid or not csec:
        raise ConfigError(
            "Missing DigiKey credentials. Set DIGIKEY_CLIENT_ID / DIGIKEY_CLIENT_SECRET "
            f"or add client_id/client_secret to {path}."
        )
    env = "sandbox" if (sandbox or data.get("environment") == "sandbox") else "production"
    host = SANDBOX_HOST if env == "sandbox" else PROD_HOST
    return Settings(
        client_id=cid, client_secret=csec, env=env, api_host=host,
        token_url=f"{host}/v1/oauth2/token",
        redirect_uri=data.get("redirect_uri", DEFAULT_REDIRECT),
        callback_port=int(data.get("callback_port", 8139)),
        locale_site=data.get("locale_site", "US"),
        locale_language=data.get("locale_language", "en"),
        locale_currency=data.get("locale_currency", "USD"),
    )
```

- [ ] **Step 5: Run test to verify it passes** — `pytest tests/test_config.py -v` → PASS. Add empty `digikey_cli/__init__.py` and `tests/conftest.py`.

- [ ] **Step 6: (Commit held)** stage `pyproject.toml digikey_cli/ tests/` — do not commit (password gate).

---

### Task 2: 2-legged auth + token cache

**Files:**
- Create: `digikey_cli/auth.py`
- Test: `tests/test_auth.py`

**Interfaces:**
- Consumes: `Settings` from Task 1.
- Produces:
  - `class AuthError(Exception)`.
  - `TOKEN_CACHE = Path.home()/".config"/"digikey"/"token.json"`.
  - `get_client_credentials_token(settings, cache_path=TOKEN_CACHE, now=time.time) -> str` — returns a cached 2-legged access token keyed by `env`, fetching a new one via `POST token_url` (`grant_type=client_credentials`) when missing or within 60s of expiry. Writes cache file `chmod 600`.
  - Cache JSON shape: `{ "<env>": {"cc": {"access_token": str, "expires_at": float}, "user": {...}} }`.

- [ ] **Step 1: Write the failing test** — `tests/test_auth.py`

```python
import json, time
import httpx, respx, pytest
from digikey_cli.config import Settings, PROD_HOST
from digikey_cli.auth import get_client_credentials_token

def _settings():
    return Settings("cid","csec","production",PROD_HOST,PROD_HOST+"/v1/oauth2/token",
                    "https://oauth-cli-relay.web.app/callback",8139,"US","en","USD")

@respx.mock
def test_fetches_and_caches(tmp_path):
    cache = tmp_path/"token.json"
    route = respx.post(PROD_HOST+"/v1/oauth2/token").mock(
        return_value=httpx.Response(200, json={"access_token":"TOK1","expires_in":600}))
    tok = get_client_credentials_token(_settings(), cache_path=cache)
    assert tok == "TOK1" and route.called
    # second call uses cache, no new HTTP
    tok2 = get_client_credentials_token(_settings(), cache_path=cache)
    assert tok2 == "TOK1" and route.call_count == 1

@respx.mock
def test_refetches_when_expired(tmp_path):
    cache = tmp_path/"token.json"
    cache.write_text(json.dumps({"production":{"cc":{"access_token":"OLD","expires_at":time.time()-1}}}))
    respx.post(PROD_HOST+"/v1/oauth2/token").mock(
        return_value=httpx.Response(200, json={"access_token":"NEW","expires_in":600}))
    assert get_client_credentials_token(_settings(), cache_path=cache) == "NEW"
```

- [ ] **Step 2: Run test → FAIL** (`pytest tests/test_auth.py -v`).

- [ ] **Step 3: Implement `digikey_cli/auth.py` (2-legged portion)**

```python
from __future__ import annotations
import json, os, time
from pathlib import Path
import httpx
from .config import Settings

class AuthError(Exception):
    pass

TOKEN_CACHE = Path.home()/".config"/"digikey"/"token.json"

def _read_cache(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

def _write_cache(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))
    os.chmod(path, 0o600)

def get_client_credentials_token(settings: Settings, cache_path: Path = TOKEN_CACHE, now=time.time) -> str:
    cache = _read_cache(cache_path)
    env = cache.get(settings.env, {})
    cc = env.get("cc")
    if cc and cc.get("expires_at", 0) > now() + 60:
        return cc["access_token"]
    resp = httpx.post(settings.token_url, data={
        "client_id": settings.client_id, "client_secret": settings.client_secret,
        "grant_type": "client_credentials"}, timeout=30)
    if resp.status_code != 200:
        raise AuthError(f"client_credentials token failed ({resp.status_code}): {resp.text}")
    tok = resp.json()
    env["cc"] = {"access_token": tok["access_token"], "expires_at": now() + tok.get("expires_in", 600)}
    cache[settings.env] = env
    _write_cache(cache_path, cache)
    return tok["access_token"]
```

- [ ] **Step 4: Run test → PASS.**
- [ ] **Step 5: (Commit held).**

---

### Task 3: HTTP client wrapper

**Files:**
- Create: `digikey_cli/client.py`
- Test: `tests/test_client.py`

**Interfaces:**
- Consumes: `Settings`, `get_client_credentials_token`.
- Produces:
  - `class ApiError(Exception)` with `.status: int`.
  - `class DigiKeyClient`:
    - `__init__(self, settings: Settings, token_provider: Callable[[], str] | None = None)` — default provider = `lambda: get_client_credentials_token(settings)`.
    - `get(self, path: str, params: dict | None = None) -> dict`
    - `post(self, path: str, json_body: dict) -> dict`
    - Both inject headers, and on `401` call token provider once more with `force_refresh` semantics (provider re-called) then retry once; map `403/404/429/5xx` to `ApiError` with clean message; on `429` sleep `Retry-After` (capped 10s) once then retry.

- [ ] **Step 1: Write failing test** — `tests/test_client.py`

```python
import httpx, respx, pytest
from digikey_cli.config import Settings, PROD_HOST
from digikey_cli.client import DigiKeyClient, ApiError

def _s(): return Settings("cid","csec","production",PROD_HOST,PROD_HOST+"/v1/oauth2/token",
                          "https://oauth-cli-relay.web.app/callback",8139,"US","en","USD")

@respx.mock
def test_get_injects_headers():
    route = respx.get(PROD_HOST+"/products/v4/manufacturers").mock(
        return_value=httpx.Response(200, json={"Manufacturers":[]}))
    c = DigiKeyClient(_s(), token_provider=lambda: "TOKX")
    out = c.get("/products/v4/manufacturers")
    assert out == {"Manufacturers":[]}
    req = route.calls.last.request
    assert req.headers["Authorization"] == "Bearer TOKX"
    assert req.headers["X-DIGIKEY-Client-Id"] == "cid"

@respx.mock
def test_404_raises_apierror():
    respx.get(PROD_HOST+"/products/v4/search/NOPE/productdetails").mock(
        return_value=httpx.Response(404, json={"detail":"not found"}))
    c = DigiKeyClient(_s(), token_provider=lambda: "T")
    with pytest.raises(ApiError) as e:
        c.get("/products/v4/search/NOPE/productdetails")
    assert e.value.status == 404
```

- [ ] **Step 2: Run → FAIL.**

- [ ] **Step 3: Implement `digikey_cli/client.py`**

```python
from __future__ import annotations
import time
from typing import Callable
import httpx
from .config import Settings
from .auth import get_client_credentials_token

class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status

class DigiKeyClient:
    def __init__(self, settings: Settings, token_provider: Callable[[], str] | None = None):
        self.s = settings
        self._token = token_provider or (lambda: get_client_credentials_token(settings))
        self._http = httpx.Client(base_url=settings.api_host, timeout=30)

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self._token()}",
            "X-DIGIKEY-Client-Id": self.s.client_id,
            "X-DIGIKEY-Locale-Site": self.s.locale_site,
            "X-DIGIKEY-Locale-Language": self.s.locale_language,
            "X-DIGIKEY-Locale-Currency": self.s.locale_currency,
            "Content-Type": "application/json",
        }

    def _request(self, method: str, path: str, *, params=None, json_body=None) -> dict:
        for attempt in range(2):
            r = self._http.request(method, path, params=params, json=json_body, headers=self._headers())
            if r.status_code == 401 and attempt == 0:
                continue  # token_provider re-invoked on retry
            if r.status_code == 429 and attempt == 0:
                time.sleep(min(float(r.headers.get("Retry-After", 1)), 10)); continue
            if r.status_code == 200:
                return r.json()
            self._raise(r)
        self._raise(r)

    def _raise(self, r: httpx.Response):
        msgs = {401:"authentication failed — check credentials or run `digikey auth login`",
                403:"forbidden — your DigiKey app may not be subscribed to this API",
                404:"not found",
                429:"rate limited — try again shortly"}
        raise ApiError(r.status_code, msgs.get(r.status_code, f"API error {r.status_code}: {r.text[:200]}"))

    def get(self, path: str, params: dict | None = None) -> dict:
        return self._request("GET", path, params=params)
    def post(self, path: str, json_body: dict) -> dict:
        return self._request("POST", path, json_body=json_body)
```

- [ ] **Step 4: Run → PASS.** (401-retry note: with a real force-refresh token provider the retry re-fetches; test with a stub provider that flips token is optional — add `test_401_retries_once` using a provider closure incrementing a counter.)
- [ ] **Step 5: (Commit held).**

---

### Task 4: Product & reference endpoint wrappers

**Files:**
- Create: `digikey_cli/products.py`
- Test: `tests/test_products.py`

**Interfaces:**
- Consumes: `DigiKeyClient`.
- Produces (all take `client: DigiKeyClient`):
  - `keyword_search(client, keywords: str, limit: int = 10, offset: int = 0, manufacturer_id: int | None = None) -> dict` → `POST /products/v4/search/keyword` body `{"Keywords":..., "Limit":..., "Offset":...}`.
  - `product_details(client, part: str) -> dict` → `GET /products/v4/search/{part}/productdetails`.
  - `product_pricing(client, part: str) -> dict` → `GET /products/v4/search/{part}/pricing`.
  - `product_media(client, part: str) -> dict` → `GET /products/v4/search/{part}/media`.
  - `product_substitutions(client, part: str) -> dict` → `GET /products/v4/search/{part}/substitutions`.
  - `categories(client) -> dict` → `GET /products/v4/categories`.
  - `manufacturers(client) -> dict` → `GET /products/v4/manufacturers`.
  - URL-encode `{part}` with `urllib.parse.quote(part, safe="")`.

- [ ] **Step 1: Failing test** — `tests/test_products.py`

```python
import httpx, respx
from digikey_cli.config import Settings, PROD_HOST
from digikey_cli.client import DigiKeyClient
from digikey_cli import products

def _c():
    s = Settings("cid","csec","production",PROD_HOST,PROD_HOST+"/v1/oauth2/token",
                 "https://oauth-cli-relay.web.app/callback",8139,"US","en","USD")
    return DigiKeyClient(s, token_provider=lambda:"T")

@respx.mock
def test_keyword_search_posts_body():
    route = respx.post(PROD_HOST+"/products/v4/search/keyword").mock(
        return_value=httpx.Response(200, json={"ProductsCount":1,"Products":[]}))
    out = products.keyword_search(_c(), "resistor", limit=5)
    assert out["ProductsCount"] == 1
    import json as J; body = J.loads(route.calls.last.request.content)
    assert body["Keywords"] == "resistor" and body["Limit"] == 5

@respx.mock
def test_product_details_encodes_part():
    respx.get(PROD_HOST+"/products/v4/search/A%2FB/productdetails").mock(
        return_value=httpx.Response(200, json={"Product":{}}))
    assert "Product" in products.product_details(_c(), "A/B")
```

- [ ] **Step 2: Run → FAIL.**

- [ ] **Step 3: Implement `digikey_cli/products.py`**

```python
from __future__ import annotations
from urllib.parse import quote
from .client import DigiKeyClient

def _pn(part: str) -> str:
    return quote(part, safe="")

def keyword_search(client: DigiKeyClient, keywords: str, limit: int = 10, offset: int = 0,
                   manufacturer_id: int | None = None) -> dict:
    body: dict = {"Keywords": keywords, "Limit": limit, "Offset": offset}
    if manufacturer_id is not None:
        body["Filters"] = {"ManufacturerIds": [manufacturer_id]}
    return client.post("/products/v4/search/keyword", body)

def product_details(client: DigiKeyClient, part: str) -> dict:
    return client.get(f"/products/v4/search/{_pn(part)}/productdetails")

def product_pricing(client: DigiKeyClient, part: str) -> dict:
    return client.get(f"/products/v4/search/{_pn(part)}/pricing")

def product_media(client: DigiKeyClient, part: str) -> dict:
    return client.get(f"/products/v4/search/{_pn(part)}/media")

def product_substitutions(client: DigiKeyClient, part: str) -> dict:
    return client.get(f"/products/v4/search/{_pn(part)}/substitutions")

def categories(client: DigiKeyClient) -> dict:
    return client.get("/products/v4/categories")

def manufacturers(client: DigiKeyClient) -> dict:
    return client.get("/products/v4/manufacturers")
```

- [ ] **Step 4: Run → PASS.**
- [ ] **Step 5: (Commit held).**

---

### Task 5: Rendering (tables vs json)

**Files:**
- Create: `digikey_cli/render.py`
- Test: `tests/test_render.py`

**Interfaces:**
- Produces:
  - `emit_json(obj) -> None` — `print(json.dumps(obj, indent=2))` to stdout.
  - `search_table(resp: dict) -> Table` — rich Table of `Products[]`: cols DK#, Mfr Part, Manufacturer, Unit Price, Stock, Description. Reads `ManufacturerProductNumber`, `Manufacturer.Name`, `UnitPrice`, `QuantityAvailable`, `Description.ProductDescription`, and DK# from `ProductVariations[0].DigiKeyProductNumber` (fallback `""`).
  - `pricing_table(resp: dict) -> Table` — from a product-details/pricing payload: price-break rows (BreakQuantity, UnitPrice, TotalPrice) pulled from `Product.ProductVariations[].StandardPricing[]` (first variation with pricing).
  - `kv_pairs(rows: list[tuple[str,str]]) -> Table` — 2-col table for detail views.
  - All rendering is null-safe (Postel): missing keys render as `"—"` via a `_g(obj, *path)` helper.

- [ ] **Step 1: Failing test** — `tests/test_render.py`

```python
from digikey_cli import render

def test_search_table_handles_missing_fields():
    resp = {"Products":[
        {"ManufacturerProductNumber":"RC0603","Manufacturer":{"Name":"Yageo"},
         "UnitPrice":0.01,"QuantityAvailable":1000,
         "Description":{"ProductDescription":"RES 10K"},
         "ProductVariations":[{"DigiKeyProductNumber":"311-10KX"}]},
        {}  # entirely empty product must not crash
    ]}
    t = render.search_table(resp)
    assert t.row_count == 2

def test_kv_pairs():
    t = render.kv_pairs([("Manufacturer","Yageo"),("Stock","1000")])
    assert t.row_count == 2
```

- [ ] **Step 2: Run → FAIL.**

- [ ] **Step 3: Implement `digikey_cli/render.py`**

```python
from __future__ import annotations
import json
from typing import Any
from rich.table import Table

DASH = "—"

def _g(obj: Any, *path, default=DASH):
    cur = obj
    for key in path:
        if isinstance(cur, list):
            cur = cur[key] if isinstance(key, int) and -len(cur) <= key < len(cur) else None
        elif isinstance(cur, dict):
            cur = cur.get(key)
        else:
            cur = None
        if cur is None:
            return default
    return cur if cur not in (None, "") else default

def emit_json(obj: Any) -> None:
    print(json.dumps(obj, indent=2))

def _dk_number(p: dict) -> str:
    return _g(p, "ProductVariations", 0, "DigiKeyProductNumber")

def search_table(resp: dict) -> Table:
    t = Table(show_lines=False)
    for c in ("DK #","Mfr Part","Manufacturer","Unit $","Stock","Description"):
        t.add_column(c, overflow="fold")
    for p in resp.get("Products") or []:
        p = p or {}
        t.add_row(str(_dk_number(p)), str(_g(p,"ManufacturerProductNumber")),
                  str(_g(p,"Manufacturer","Name")), str(_g(p,"UnitPrice")),
                  str(_g(p,"QuantityAvailable")), str(_g(p,"Description","ProductDescription")))
    return t

def pricing_table(resp: dict) -> Table:
    t = Table(); [t.add_column(c) for c in ("Qty Break","Unit $","Total $")]
    prod = resp.get("Product", resp)
    variations = prod.get("ProductVariations") or []
    pricing = []
    for v in variations:
        if v.get("StandardPricing"):
            pricing = v["StandardPricing"]; break
    for row in pricing:
        t.add_row(str(_g(row,"BreakQuantity")), str(_g(row,"UnitPrice")), str(_g(row,"TotalPrice")))
    return t

def kv_pairs(rows: list[tuple[str,str]]) -> Table:
    t = Table(show_header=False); t.add_column("k", style="bold"); t.add_column("v")
    for k,v in rows: t.add_row(k, str(v))
    return t
```

- [ ] **Step 4: Run → PASS.**
- [ ] **Step 5: (Commit held).**

---

### Task 6: CLI commands (2-legged surface)

**Files:**
- Create: `digikey_cli/cli.py`
- Test: extend `tests/test_products.py` or new `tests/test_cli.py` using `typer.testing.CliRunner` + `respx`.

**Interfaces:**
- Consumes: everything above.
- Produces: `app = typer.Typer()`. Global options via a callback storing `sandbox`, `json_out`, `verbose` on `ctx.obj`. Commands: `search`, `product`, `pricing`, `media`, `substitutions`, `categories`, `manufacturers`. Each builds `Settings` (`load_settings(sandbox=...)`), a `DigiKeyClient`, calls the products fn; on `--json` calls `emit_json`, else prints the rich table/kv; catches `ConfigError`/`AuthError`/`ApiError` → prints to stderr, `raise typer.Exit(code)`.

- [ ] **Step 1: Failing test** — `tests/test_cli.py`

```python
import httpx, respx
from typer.testing import CliRunner
from digikey_cli.cli import app
from digikey_cli.config import PROD_HOST

runner = CliRunner()

@respx.mock
def test_search_json(monkeypatch, tmp_path):
    monkeypatch.setenv("DIGIKEY_CLIENT_ID","cid"); monkeypatch.setenv("DIGIKEY_CLIENT_SECRET","csec")
    respx.post(PROD_HOST+"/v1/oauth2/token").mock(return_value=httpx.Response(200, json={"access_token":"T","expires_in":600}))
    respx.post(PROD_HOST+"/products/v4/search/keyword").mock(
        return_value=httpx.Response(200, json={"ProductsCount":1,"Products":[{"ManufacturerProductNumber":"X"}]}))
    monkeypatch.setattr("digikey_cli.auth.TOKEN_CACHE", tmp_path/"t.json")
    res = runner.invoke(app, ["search","resistor","--json","--limit","1"])
    assert res.exit_code == 0 and '"ProductsCount": 1' in res.stdout

@respx.mock
def test_missing_creds_exit_code(monkeypatch):
    monkeypatch.delenv("DIGIKEY_CLIENT_ID", raising=False); monkeypatch.delenv("DIGIKEY_CLIENT_SECRET", raising=False)
    monkeypatch.setattr("digikey_cli.config.DEFAULT_CONFIG", __import__("pathlib").Path("/nonexistent"))
    res = runner.invoke(app, ["manufacturers"])
    assert res.exit_code == 2
```

- [ ] **Step 2: Run → FAIL.**

- [ ] **Step 3: Implement `digikey_cli/cli.py`**

```python
from __future__ import annotations
import sys
import typer
from rich.console import Console
from .config import load_settings, ConfigError
from .auth import AuthError
from .client import DigiKeyClient, ApiError
from . import products, render

app = typer.Typer(add_completion=False, help="DigiKey API command-line client.")
err = Console(stderr=True)
out = Console()

@app.callback()
def main(ctx: typer.Context,
         sandbox: bool = typer.Option(False, "--sandbox", help="Use the DigiKey sandbox host."),
         json_out: bool = typer.Option(False, "--json", help="Emit raw JSON."),
         verbose: bool = typer.Option(False, "--verbose")):
    ctx.obj = {"sandbox": sandbox, "json": json_out, "verbose": verbose}

def _client(ctx) -> tuple[DigiKeyClient, dict]:
    o = ctx.obj
    settings = load_settings(sandbox=o["sandbox"])
    return DigiKeyClient(settings), o

def _fail(o, msg: str, status, code: int):
    # Agent-facing: structured error on stdout in --json mode, human line on stderr always.
    if o.get("json"):
        render.emit_json({"error": msg, "status": status})
    err.print(f"[red]{msg}[/red]")
    raise typer.Exit(code)

def _run(ctx, fn, table_fn=None, kv=None):
    o = ctx.obj
    try:
        client, o = _client(ctx)
        data = fn(client)
    except ConfigError as e:
        _fail(o, str(e), None, 2)
    except AuthError as e:
        _fail(o, f"auth: {e}", None, 2)
    except ApiError as e:
        _fail(o, str(e), e.status, 1 if e.status == 404 else 3)
    if o["json"]:
        render.emit_json(data)
    elif kv is not None:
        out.print(render.kv_pairs(kv(data)))
    elif table_fn is not None:
        out.print(table_fn(data))
    else:
        render.emit_json(data)

@app.command()
def search(ctx: typer.Context, keyword: str, limit: int = 10,
           manufacturer: int = typer.Option(None, "--manufacturer")):
    _run(ctx, lambda c: products.keyword_search(c, keyword, limit=limit, manufacturer_id=manufacturer),
         table_fn=render.search_table)

@app.command()
def product(ctx: typer.Context, part: str):
    _run(ctx, lambda c: products.product_details(c, part), table_fn=None)

@app.command()
def pricing(ctx: typer.Context, part: str):
    _run(ctx, lambda c: products.product_pricing(c, part), table_fn=render.pricing_table)

@app.command()
def media(ctx: typer.Context, part: str):
    _run(ctx, lambda c: products.product_media(c, part))

@app.command()
def substitutions(ctx: typer.Context, part: str):
    _run(ctx, lambda c: products.product_substitutions(c, part))

@app.command()
def categories(ctx: typer.Context):
    _run(ctx, lambda c: products.categories(c))

@app.command()
def manufacturers(ctx: typer.Context):
    _run(ctx, lambda c: products.manufacturers(c))
```

- [ ] **Step 4: Run → PASS.**
- [ ] **Step 5: Live smoke (manual)** — with real creds: `python -m digikey_cli.cli search "resistor 10k 0603" --limit 3` shows a table; `--json` pipes to jq. Record outcome.
- [ ] **Step 6: (Commit held).**

---

### Task 7: 3-legged login (relay + loopback) + auth commands

**Files:**
- Modify: `digikey_cli/auth.py` (add 3-legged), `digikey_cli/cli.py` (add `auth` sub-app)
- Test: `tests/test_auth.py` (add state/nonce + exchange tests)

**Interfaces:**
- Consumes: `Settings`.
- Produces:
  - `make_state(port: int, nonce: str) -> str` → `f"{port}:{nonce}"`; `parse_state(state) -> tuple[int,str]`.
  - `build_authorize_url(settings, state) -> str` → `<host>/v1/oauth2/authorize?response_type=code&client_id=..&redirect_uri=..&state=..`.
  - `exchange_code(settings, code) -> dict` → `POST token_url` `grant_type=authorization_code` with `code`, `redirect_uri`, client id/secret; returns token json (`access_token`,`refresh_token`,`expires_in`).
  - `get_user_token(settings, cache_path=TOKEN_CACHE, now=time.time) -> str` → returns fresh 3-legged access token, refreshing via `grant_type=refresh_token` when expired; raises `AuthError("run `digikey auth login`")` if no refresh token cached.
  - `login(settings, manual: bool=False, open_browser=webbrowser.open, cache_path=TOKEN_CACHE) -> None` → runs loopback `http.server` on `settings.callback_port`, builds authorize URL with `make_state`, opens browser; captures `code` from the loopback `/callback`; verifies nonce; calls `exchange_code`; stores `{"user":{"refresh_token","access_token","expires_at"}}` under env. `--manual` prints URL and reads pasted redirected URL/code from stdin instead of running the server.
  - `logout(settings, cache_path=TOKEN_CACHE)` → removes `user` key for env.

- [ ] **Step 1: Failing tests** — add to `tests/test_auth.py`

```python
from digikey_cli.auth import make_state, parse_state, build_authorize_url, exchange_code, get_user_token, AuthError
import httpx, respx, time, json, pytest
from digikey_cli.config import Settings, PROD_HOST

def _s(): return Settings("cid","csec","production",PROD_HOST,PROD_HOST+"/v1/oauth2/token",
                          "https://oauth-cli-relay.web.app/callback",8139,"US","en","USD")

def test_state_roundtrip():
    st = make_state(8139, "abc123")
    assert parse_state(st) == (8139, "abc123")

def test_authorize_url_has_params():
    u = build_authorize_url(_s(), "8139:n")
    assert "response_type=code" in u and "client_id=cid" in u
    assert "redirect_uri=https%3A%2F%2Foauth-cli-relay.web.app%2Fcallback" in u

@respx.mock
def test_exchange_code():
    respx.post(PROD_HOST+"/v1/oauth2/token").mock(
        return_value=httpx.Response(200, json={"access_token":"A","refresh_token":"R","expires_in":1800}))
    tok = exchange_code(_s(), "thecode")
    assert tok["refresh_token"] == "R"

@respx.mock
def test_user_token_refreshes(tmp_path):
    cache = tmp_path/"t.json"
    cache.write_text(json.dumps({"production":{"user":{"refresh_token":"R","access_token":"OLD","expires_at":time.time()-1}}}))
    respx.post(PROD_HOST+"/v1/oauth2/token").mock(
        return_value=httpx.Response(200, json={"access_token":"FRESH","expires_in":1800}))
    assert get_user_token(_s(), cache_path=cache) == "FRESH"

def test_user_token_no_login_raises(tmp_path):
    with pytest.raises(AuthError):
        get_user_token(_s(), cache_path=tmp_path/"none.json")
```

- [ ] **Step 2: Run → FAIL.**

- [ ] **Step 3: Implement 3-legged additions in `digikey_cli/auth.py`**

```python
import secrets, webbrowser, urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

def make_state(port: int, nonce: str) -> str:
    return f"{port}:{nonce}"

def parse_state(state: str) -> tuple[int, str]:
    port, _, nonce = state.partition(":")
    return int(port), nonce

def build_authorize_url(settings: Settings, state: str) -> str:
    q = urllib.parse.urlencode({
        "response_type": "code", "client_id": settings.client_id,
        "redirect_uri": settings.redirect_uri, "state": state})
    return f"{settings.api_host}/v1/oauth2/authorize?{q}"

def exchange_code(settings: Settings, code: str) -> dict:
    r = httpx.post(settings.token_url, data={
        "code": code, "client_id": settings.client_id, "client_secret": settings.client_secret,
        "redirect_uri": settings.redirect_uri, "grant_type": "authorization_code"}, timeout=30)
    if r.status_code != 200:
        raise AuthError(f"code exchange failed ({r.status_code}): {r.text}")
    return r.json()

def _store_user(cache_path, env, tok, now):
    cache = _read_cache(cache_path); e = cache.get(env, {})
    e["user"] = {"refresh_token": tok.get("refresh_token") or e.get("user",{}).get("refresh_token"),
                 "access_token": tok["access_token"], "expires_at": now() + tok.get("expires_in", 1800)}
    cache[env] = e; _write_cache(cache_path, cache)

def get_user_token(settings: Settings, cache_path: Path = TOKEN_CACHE, now=time.time) -> str:
    cache = _read_cache(cache_path); user = cache.get(settings.env, {}).get("user")
    if not user or not user.get("refresh_token"):
        raise AuthError("no account login found — run `digikey auth login`")
    if user.get("expires_at", 0) > now() + 60:
        return user["access_token"]
    r = httpx.post(settings.token_url, data={
        "refresh_token": user["refresh_token"], "client_id": settings.client_id,
        "client_secret": settings.client_secret, "grant_type": "refresh_token"}, timeout=30)
    if r.status_code != 200:
        raise AuthError(f"refresh failed ({r.status_code}) — run `digikey auth login`")
    tok = r.json(); tok.setdefault("refresh_token", user["refresh_token"])
    _store_user(cache_path, settings.env, tok, now); return tok["access_token"]

class _Catch(BaseHTTPRequestHandler):
    code = None; state = None
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/callback":
            self.send_response(404); self.end_headers(); return
        q = urllib.parse.parse_qs(parsed.query)
        _Catch.code = (q.get("code") or [None])[0]
        _Catch.state = (q.get("state") or [None])[0]
        self.send_response(200); self.send_header("Content-Type","text/html"); self.end_headers()
        self.wfile.write(b"<h2>DigiKey login complete. You can close this tab.</h2>")
    def log_message(self, *a): pass

def login(settings: Settings, manual: bool = False, open_browser=webbrowser.open,
          cache_path: Path = TOKEN_CACHE, now=time.time) -> None:
    nonce = secrets.token_urlsafe(16)
    state = make_state(settings.callback_port, nonce)
    url = build_authorize_url(settings, state)
    if manual:
        print(f"Open this URL, authorize, then paste the full redirected URL (or code):\n{url}")
        pasted = input("> ").strip()
        code = pasted
        if "code=" in pasted:
            qs = urllib.parse.urlparse(pasted).query or pasted.split("?",1)[-1]
            code = (urllib.parse.parse_qs(qs).get("code") or [pasted])[0]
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

def logout(settings: Settings, cache_path: Path = TOKEN_CACHE) -> None:
    cache = _read_cache(cache_path)
    if settings.env in cache:
        cache[settings.env].pop("user", None); _write_cache(cache_path, cache)
```

- [ ] **Step 4: Add `auth` sub-app to `cli.py`**

```python
from . import auth as _auth

auth_app = typer.Typer(help="OAuth login for account APIs.")
app.add_typer(auth_app, name="auth")

@auth_app.command("login")
def auth_login(ctx: typer.Context, manual: bool = typer.Option(False, "--manual")):
    settings = load_settings(sandbox=ctx.obj["sandbox"])
    try: _auth.login(settings, manual=manual)
    except (ConfigError, AuthError) as e:
        err.print(f"[red]{e}[/red]"); raise typer.Exit(2)

@auth_app.command("status")
def auth_status(ctx: typer.Context):
    settings = load_settings(sandbox=ctx.obj["sandbox"])
    try:
        tok = _auth.get_user_token(settings)
        out.print(f"[green]Logged in[/green] ({settings.env}); token ...{tok[-6:]}")
    except AuthError as e:
        out.print(f"[yellow]{e}[/yellow]")

@auth_app.command("logout")
def auth_logout(ctx: typer.Context):
    settings = load_settings(sandbox=ctx.obj["sandbox"])
    _auth.logout(settings); out.print("Logged out.")
```

- [ ] **Step 5: Run → PASS** (`pytest tests/test_auth.py -v`).
- [ ] **Step 6: (Commit held).**

---

### Task 8: Account quotes / MyLists (deferred-verify)

**Files:**
- Create: `digikey_cli/quotes.py`; add `quote`/`lists` commands to `cli.py`.
- Test: `tests/test_quotes.py`.

**Note:** The exact V4 paths for MyLists/quotes live outside Product Information and are **verified live during this task** (they need an authenticated account + possibly an existing list). Implement `quotes.py` wrappers against the paths confirmed from `developer.digikey.com` at execution time, using a `DigiKeyClient` whose `token_provider=lambda: get_user_token(settings)` (3-legged). Mirror the Task 4/6 test+command pattern. If a live account has no lists to read, ship the `lists` read path + a clearly-marked `# VERIFY` on any write path and file a bd issue rather than guessing a payload.

- [x] **Step 1:** Paths confirmed live (not from the portal — by probing with a
  real account token). `GET /quoting/v4/quotes` → `{TotalQuotes, Quotes[]}`;
  `GET /quoting/v4/quotes/{quoteId}` → one quote; no `/items` sub-resource.
  **MyLists is blocked**: `/mylists/v1/*` returns 401 *"You are not subscribed
  to this API"*, a per-app portal subscription. `lists` therefore ships as
  nothing at all rather than a guess — tracked in `precor-9_3x-afi`.
- [x] **Step 2–5:** `quotes.py` + `quote list` / `quote show`, respx-mocked
  tests, `token_user=True`. Live-verified against the account (0 quotes → empty
  table, unknown id → exit 1 with `{"error":"not found","status":404}`).
  Commit held.

---

### Task 9: README + docs currency

**Files:**
- Create: `digikey-api/README.md`
- Modify: spec `Status` → implemented.

- [ ] **Step 1:** README: install (`pip install -e .`), config location, `auth login`, example commands with real output, `--json | jq` example, `--sandbox`, link to `oauth-cli-relay`.
- [ ] **Step 2:** Run full suite `pytest -q`; record pass count.
- [ ] **Step 3:** Track follow-ups in bd (quotes write paths, more reference commands). Commit held.

---

## Self-Review

- **Spec coverage:** auth (2+3 legged) → T2/T7; product/pricing/media/subs/categories/manufacturers → T4/T6; quotes/lists → T8; config+env+sandbox → T1; render tables+json → T5; error handling+exit codes → T3/T6; relay redirect → T7; tests unit+live → all + T6/T9. Covered.
- **Placeholders:** none (T8 is intentionally a live-verify task with a concrete fallback rule, not a blank TODO).
- **Type consistency:** `Settings` fields, `DigiKeyClient.get/post`, `get_client_credentials_token`/`get_user_token`, `_read_cache`/`_write_cache`, `make_state`/`parse_state` names consistent across T1–T8.
