# digikey — DigiKey API CLI

A command-line client for the DigiKey APIs, built to be driven by **an AI agent
as much as a human**. Product search, part details, live pricing/availability,
reference data, and 3-legged account auth. Human-readable tables by default;
`--json` on any command for a stable, parseable payload.

## Install

The quickest way — installs the `digikey` command onto your PATH in an
isolated environment, no clone needed:

```bash
pipx install git+https://github.com/scottmsilver/digikey-api
# or, into the current environment:
pip install git+https://github.com/scottmsilver/digikey-api
```

For local development (editable, with the test extras):

```bash
git clone https://github.com/scottmsilver/digikey-api
cd digikey-api
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"       # installs the `digikey` command
```

Requires Python 3.11+.

## Configure (no secrets in code)

You need a DigiKey app first: register at
[developer.digikey.com](https://developer.digikey.com), create an organization
and a **Production** app, and subscribe it to the APIs you want — Product
Information, Quoting, and MyLists are separate subscriptions, and a missing one
fails at request time with "You are not subscribed to this API", not at login.

Put the app's credentials in `~/.config/digikey/config.toml` (chmod 600):

```toml
client_id = "..."
client_secret = "..."
# environment = "sandbox"     # optional; --sandbox flag also works
```

Or use the environment (these win over the file):

```bash
export DIGIKEY_CLIENT_ID=...
export DIGIKEY_CLIENT_SECRET=...
```

## Use

```bash
digikey search "10k 0603 resistor" --limit 5     # human table
digikey --json search "STM32F103" | jq '.Products[0]'
digikey product 311-10.0KHRTR-ND                 # full details (JSON)
digikey pricing 311-10.0KHRTR-ND                 # price-break table
digikey media 296-1234-ND                        # datasheets / images
digikey substitutions 296-1234-ND
digikey alternatepackaging LM317LIDR          # cut tape / reel / tube
digikey recommended LM317LIDR
digikey categories
digikey manufacturers
digikey --sandbox search "resistor"              # sandbox host

digikey search "wifi module" --manufacturer 1904 # narrow to one maker
```

Two things worth knowing about `search`:

- `--limit` is capped at **50** by DigiKey. Asking for more is rejected locally
  (exit 1) rather than spending a round-trip on a 400.
- `--manufacturer` takes an id from `digikey manufacturers`, not a name.

### Account APIs (quotes) — one-time login

These need 3-legged OAuth. Register the redirect URI
`https://oauth-cli-relay.web.app/callback` in your DigiKey app first (an
unregistered value fails with `{"ErrorCode": "invalid_request", "Error":
"Invalid redirection uri ..."}`), then:

```bash
digikey auth login          # opens a browser; stores a refresh token
digikey auth status
digikey auth logout

digikey quote list                  # quotes on your account (table)
digikey --json quote list --limit 50
digikey --json quote show 8823      # one quote with its line items
```

`auth login --manual` works headless (paste the redirected URL back).

## Pricing out a project

`list` wraps MyLists: build a BOM on your DigiKey account and let DigiKey cost
it. Nothing is computed locally — the prices, minimum order quantities, and
reel fees below all come back from the API.

```bash
digikey list create "treadmill-rev-c"          # prints a list id
digikey list add JGXZG3ZO12 LM317LIDR:250 1965-ESP32-WROOM-32E-N4TR-ND:10
digikey list show JGXZG3ZO12                   # the costed BOM
digikey list url JGXZG3ZO12                    # the page where you buy it
digikey list ls
digikey list rm JGXZG3ZO12 <uniqueId>          # uniqueId from `list show --json`
digikey list delete JGXZG3ZO12                 # prompts; --yes to skip
```

`list show` prints one row per **packaging option**, because packaging is the
whole decision. The same 250 pieces of one part:

| Pack | DK # | Buy Qty | Unit $ | Ext $ | Note |
|---|---|---|---|---|---|
| CT | 296-20678-1-ND | 250 | 0.15992 | **39.98** | |
| DKR | 296-20678-6-ND | 250 | 0.18792 | 46.98 | +$7.00 reel fee |
| TR | 296-20678-2-ND | 2500 | 0.13821 | 345.53 | MOQ 2500 |

### Two traps, both real

**A part that doesn't match is accepted silently.** MyLists takes any string,
returns 200 with a UniqueId, and stores it unpriced — so it contributes $0 and
the BOM still looks complete. `list show` marks those lines `NOT FOUND — not
priced` and warns on stderr. It also frequently will **not** resolve a
manufacturer part number that `digikey search` finds (`ESP32-WROOM-32E-N4`
fails; the DigiKey number `1965-ESP32-WROOM-32E-N4TR-ND` works). Prefer DigiKey
part numbers here.

**You cannot buy from the CLI.** No ordering API is reachable by this app —
every order/cart path 404s. `list url` prints the digikey.com page; add the
list to your cart and check out there.

## For agent callers

- `digikey --help` summarizes the whole capability surface, the auth model, the
  error contract, and config — read it to learn what the tool can give.
- Every command's `--help` states its inputs and the **shape of what it returns**.
- `--json` prints the raw DigiKey payload to stdout (stable keys). On failure in
  `--json` mode you get `{"error": <msg>, "status": <http|null>}` on stdout.
- Exit codes: `0` ok · `1` not-found/usage · `2` auth/credentials · `3` api/network.
- "No results" is success, not an error: an unknown part exits `0` from `pricing`
  with `{"ProductsCount": 0, ...}`, and an empty account exits `0` from
  `quote list` with `{"TotalQuotes": 0, ...}`. Use `product` when you need a
  missing part to be an error (it 404s → exit 1).

## How auth works

- **App-only (2-legged)** for product/reference/pricing — just Client ID/Secret.
- **Account (3-legged)** for quotes — the CLI runs a local loopback server
  and registers the static Firebase relay `oauth-cli-relay.web.app/callback` as
  the OAuth redirect (providers require HTTPS; a CLI has none). The relay forwards
  the code to loopback; **the CLI does the token exchange, so the client secret
  never leaves this machine.** Relay source: the `oauth-cli-relay` project.

## Test

```bash
pytest              # unit tests (mocked HTTP), live tests skipped
pytest -m live      # live smoke tests against the real API (needs credentials)
```

## Layout

```
digikey_cli/  config.py  auth.py  client.py  products.py  quotes.py  lists.py
              render.py  cli.py
tests/        unit tests + test_live.py (opt-in)
docs/superpowers/  specs/ + plans/
```
