# GREMLIN Tank Monitoring — client library & CLI

Client for the Angus Energy **GREMLIN** tank-monitor consumer API, reverse-engineered
from the Android app (v5.1.5 plain-JS bundle, cross-checked against v5.9.5 Hermes
bytecode — full endpoint reference in [`GREMLIN_API.md`](GREMLIN_API.md)).

The protocol behaviors of the app are reproduced exactly:

- `x-access-token` auth via `POST /consumer/signIn`, token persisted in the OS keyring
- tank status = `GET /consumer/api` + `GET /consumer/api/tanks/{key}/levels`
  (newest-first, top-30, percent `floor(clamp(0,100))`, `"Tank #N"` name fallback)
- constants catalogs from the v5.9.5 host, incl. the JSON-encoded-strings-inside-JSON envelope
- server-driven `/tms/validate` polling (`canContinue`/`canRetry`)
- the monitor's local WiFi-setup AP (`http://192.168.4.1`, `TEKSettings={'SURL':…,'SPORT':…}`)

## Quick start (uv)

```bash
uv sync                  # create .venv and install (httpx, pydantic, tenacity, typer, rich, keyring)

uv run gremlin login myuser          # sign in once; token goes into the OS keyring
uv run gremlin status -u myuser       # tank report (no password needed after login)
uv run gremlin status -u myuser --json # machine-readable, for scripts / cron / HA
uv run gremlin levels -u myuser 7     # reading history for tank key 7
uv run gremlin catalogs               # monitor models + tank geometry presets (no auth)
uv run gremlin validate 00012345 --type 1 -u myuser
```

Other useful flags: `--host legacy` (the still-live v5.1.5 host `support.paygo.net`),
`--token <jwt> --subscriber-id 12345` (skip login), `--days 30` (v5.9.5-style
`?startDate=` levels window), `-v` (DEBUG log of every HTTP request/response),
`--no-keyring` (no credential store).

### Library use

```python
from gremlin import GremlinClient

with GremlinClient() as client:
    client.login("myuser", "mypassword")
    report = client.get_tank_status()
    for tank in report.tanks:
        print(tank.display_name, f"{tank.percent}%", tank.volume_gallons)
```

A 401 with stored credentials triggers exactly one automatic re-login and replays
the request (`GremlinAuth`). Transport failures during `login()` are retried
(tenacity, app-style ×5); authentication failures are not.

## Layout

| Path | Purpose |
|---|---|
| `gremlin/` | the package: `models.py` (pydantic wire contracts), `auth.py`, `transport.py`, `api/` (endpoint groups), `cli.py` |
| `tests/` | respx-mocked contract tests incl. the app-mirroring rules |
| `reference/gremlin_client.py` | zero-dependency stdlib client — runs anywhere, no install |
| `hermes_strings.py` | HBC v74–v96 string-table extractor (how v5.9.5 was diffed) |
| `GREMLIN_API.md` | the full API reference + v5.1.5→v5.9.5 delta |

## Development

```bash
uv sync                       # includes the dev group (pytest, respx)
uv run pytest                 # contract tests, fully offline
```
