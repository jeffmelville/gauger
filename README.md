# gauger — client library & CLI for GREMLIN® tank monitors

*gauger* (n.) — one who measures the contents of a tank. This is a digital one.

Unofficial client for the Angus Energy **GREMLIN** oil/propane tank-monitor
consumer API, reverse-engineered from the official Android app
(v5.1.5's plain-JS bundle, cross-checked against v5.9.5's Hermes bytecode).
The name avoids the crowded `gremlin` namespace on PyPI
(Apache TinkerPop's graph client lives there).

Everything the app does on the wire, this repo reproduces — and documents:

- **[`GREMLIN_API.md`](GREMLIN_API.md)** — full endpoint reference: hosts, auth
  model, request/response shapes, quirks, and the v5.1.5 → v5.9.5 delta
  (host moves to `brite2.com`, dead services, new `?startDate=` param)
- **`gauger` package + CLI** — typed, tested, production-shaped async client
  (httpx, pydantic, tenacity, typer, rich, keyring)
- **`reference/gremlin_client.py`** — the same API in one zero-dependency
  stdlib file that runs anywhere, no install required

## Requirements

- [uv](https://docs.astral.sh/uv/) — or any Python ≥ 3.11 with the
  dependencies from `pyproject.toml`
- A GREMLIN app account (the same username/password you use in the mobile app)

## Quick start

```bash
uv sync                                # create .venv, install everything

uv run gauger login myuser             # sign in once; token → OS keyring
uv run gauger status -u myuser         # tank report; no password needed now
uv run gauger status -u myuser --json  # machine-readable (cron / scripts / HA)
uv run gauger levels -u myuser 7       # reading history for tank key 7
uv run gauger catalogs                 # monitor models + tank presets (no auth)
uv run gauger validate 00012345 --type 1 -u myuser
```

Passwords are prompted with hidden input — never passed on the command line
unless you explicitly use `-p`.

### Example `status` output

```
┌───────── GREMLIN Tank Status ─────────┐
│ Customer : Jane Doe   (Acct A-99)     │
│ Address  : 1 Oil Ln Anytown, NY 12345 │
│ Phone    : 5551234567                  │
└───────────────────────────────────────┘
[0] Tank #1  (key=7)
 Fill level       █████████░░░░░░░░░░░ 46%
 Est. volume      ~502 gallons (as of 2026-11-18)
 Last delivery    2026-10-12
 Next delivery    2026-11-29
 Recent readings  Date         Percent  Gallons
                  2026-11-20     40.0%      500
                  ...

[1] Garage  (key=9)
 Fill level  █░░░░░░░░░░░░░░░░░░░ 8%  LOW!
```

Under 10% the gauge turns red and flags `LOW!`, matching the app's threshold.

## CLI reference

Global options go **before** the subcommand:

```bash
uv run gauger [global options] <command> [command options]
```

| Global | Purpose |
|---|---|
| `--host current\|legacy\|<url>` | `current` → `https://brite2.com` (v5.9.5), `legacy` → `https://support.paygo.net` (v5.1.5, still live), or any base URL |
| `--timeout SECONDS` | per-request timeout (default 20, the app's own setting) |
| `--no-keyring` | don't read/write the OS credential store |
| `-v / --verbose` | DEBUG request/response metadata log (headers masked; bodies redacted) |

| Command | Purpose | Notable options |
|---|---|---|
| `status` | customer + tank fill-level report | `--days N` (v5.9.5-style `?startDate=` window), `--history N`, `--json` |
| `levels KEY` | reading history for one tank (newest-first, top 30) | `--days N`, `--json` |
| `login USER` | sign in, persist token to the OS keyring | `-p` (else hidden prompt) |
| `logout USER` | remove the stored token | |
| `catalogs` | monitor models + tank geometry presets — no auth needed | `--json` |
| `validate SERIAL` | `POST /tms/validate` + server-driven polling | `--type`, `--attempts`, `--delay` |

Commands needing auth accept `-u/--username`, `-p/--password`,
`--token` + `--subscriber-id`/`--dealer-id` (skip login entirely).

## Using it as a library

Every network method is native asyncio:

```python
import asyncio

from gauger import GremlinClient


async def main() -> None:
    async with GremlinClient() as client:
        await client.login("myuser", "mypassword")   # or client.use_token(...)
        report = await client.get_tank_status()
        for tank in report.tanks:
            print(tank.display_name, f"{tank.percent}%", tank.volume_gallons)

        # every endpoint group is available, typed by pydantic models:
        #   await client.get_consumer_data()          -> ConsumerData
        #   await client.get_tank_levels(7)           -> list[Level]
        #   await client.get_monitor_types()          -> list[MonitorType]
        #   await client.wait_for_monitor("00012345", 1)
        #   await client.device_set_wifi(ssid, password)   # monitor setup AP


asyncio.run(main())
```

`use_token()` stays synchronous because it only updates in-memory state and
does not perform keyring or network I/O. A client should be created, used, and
closed within one event loop; `async with` or `await client.close()` releases
both HTTP connection pools.

### Upgrading from 3.x

Version 4.0 converted `GremlinClient` from synchronous to asynchronous:

| 3.x | 4.x |
|---|---|
| `with GremlinClient() as client:` | `async with GremlinClient() as client:` |
| `client.login(...)` | `await client.login(...)` |
| `client.get_tank_status()` | `await client.get_tank_status()` |
| `client.close()` | `await client.close()` |
| `client.use_token(...)` | `client.use_token(...)` (unchanged) |

The models, exception types, CLI commands, wire behavior, timeouts, and
retry rules are unchanged. Provisioning polling and login backoff now sleep
asynchronously and are cancellable.

### How auth works

- `POST /consumer/signIn` returns a token, sent as `x-access-token` on every
  authenticated call — exactly the app's scheme
- The token persists in the OS keyring (Windows Credential Manager /
  macOS Keychain / Secret Service), with `GREMLIN_TOKEN` env var as fallback;
  after one `login`, commands only need `-u`
- On a 401 **with** credentials in memory, `GremlinAuth` re-signs-in once and
  replays the request automatically; without credentials you get the server's
  own error message
- Concurrent 401s share one re-login: an async lock plus a request/session
  version check prevents a refresh storm
- Keyring access is moved to a worker thread so OS credential stores cannot
  block the event loop
- `login()` retries transport failures (app-style ×5) but never retries bad
  credentials

## Fidelity to the app

The library deliberately reproduces the app's client-side rules (each one
pinned by a test):

| Rule | Where |
|---|---|
| newest reading = current status; history sorted newest-first, top 30 | `TankAPI.get_tank_levels` |
| fill percent = `floor(clamp(percent, 0, 100))` | `TankAPI.get_tank_status` |
| numeric tank names render as `Tank #<name>` | `Tank.display_name` |
| stale `nextDeliveryDate` (date+1 in the past) is hidden | `TankStatus.next_delivery_active` |
| levels window uses `?startDate=` (v5.9.5) | `--days` / `start_date=` |
| tank keys/names/account numbers arrive as JSON **numbers** on the wire | `models.WireString` coercion |
| constants are JSON-encoded strings *inside* JSON | `models.JsonEncoded` |
| `/tms/validate` retries only while the server says `canRetry` | `ProvisioningAPI.wait_for_monitor` |
| tenant code GUID on password changes | `config.TENANT_CODE` |
| device provisioning: `TEKSettings={'SURL':…,'SPORT':…}` plain-string body, `{ssid,password}` JSON | `DeviceAPI` |

## Project layout

| Path | Purpose |
|---|---|
| `gauger/` | the package: `models.py` (pydantic wire contracts), `auth.py`, `transport.py` (two httpx clients = the app's two hosts), `api/` endpoint groups, `cli.py` |
| `tests/` | respx-mocked contract, async, and CLI tests — fully offline |
| `reference/gremlin_client.py` | zero-dependency synchronous stdlib client — run directly with `python reference/gremlin_client.py -u user` |
| `hermes_strings.py` | HBC v74–v96 string-table extractor — the tool used to diff v5.9.5 |
| `GREMLIN_API.md` | the full API reference + evidence index |

## Development

```bash
uv sync        # includes the dev group (pytest, pytest-asyncio, respx)
uv run pytest  # contract, async, and CLI tests; no network needed
```

## Notes & quirks

- **Host history:** the v5.9.5 app moved to `https://brite2.com`; the v5.1.5
  host `https://support.paygo.net` still serves every endpoint (both verified
  live, Nov 2026). The original constants hosts (`*.aa-api.com`) are dead and
  were removed from the app — catalogs now live on
  `https://tank-monitor.brite2.com/`.
- **Console encoding:** the status gauge uses block glyphs; use a UTF-8
  terminal (Windows Terminal is fine — legacy cp1252 consoles will mangle it).
- **Scope:** an interoperability client for your *own* tank data, built from
  static analysis of the app. No server-side sources were used.

## License

MIT — as declared in `pyproject.toml`.

## AI authorship

This repository is entirely AI-coded.
