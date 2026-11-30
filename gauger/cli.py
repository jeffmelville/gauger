"""Typer CLI: ``gauger status | levels | login | logout | catalogs | validate``.

Global options (before the subcommand): ``--host``, ``--timeout``,
``--no-keyring``, ``-v`` — e.g. ``gauger --host legacy status -u alice``.

The library is async; each CLI invocation bridges into one event loop around
its complete command workflow.
"""

from __future__ import annotations

import asyncio
import json as _json
import logging
from datetime import date, timedelta
from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .api import GremlinClient
from .config import DEFAULT_TIMEOUT, Hosts
from .exceptions import AuthenticationError, GremlinAPIError
from .models import TankStatusReport, ValidateResult

app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode="rich",
    help="Angus Energy GREMLIN tank monitor client (reverse-engineered API).",
)
OUT = Console()
ERR = Console(stderr=True)

_state = {"host": "current", "timeout": DEFAULT_TIMEOUT, "use_keyring": True}


@app.callback()
def _root(
    host: str = typer.Option(
        "current", "--host",
        help="'current' (brite2.com) | 'legacy' (support.paygo.net) | a full base URL"),
    timeout: float = typer.Option(DEFAULT_TIMEOUT, "--timeout", help="Per-request timeout (s)"),
    no_keyring: bool = typer.Option(
        False, "--no-keyring", help="Do not read/write the OS credential store"),
    verbose: bool = typer.Option(
        False, "-v", "--verbose", help="DEBUG logging of every HTTP request/response"),
) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(levelname)-7s %(message)s",
    )
    # our transport hook already logs every request/response pair
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _state.update(host=host, timeout=timeout, use_keyring=not no_keyring)


def _client() -> GremlinClient:
    host = _state["host"]
    if host.startswith("http://") or host.startswith("https://"):
        hosts = Hosts(consumer=host.rstrip("/"))
    elif host == "legacy":
        hosts = Hosts.legacy()
    else:
        hosts = Hosts.current()
    return GremlinClient(hosts=hosts, timeout=_state["timeout"], use_keyring=_state["use_keyring"])


async def _authenticate(
    client: GremlinClient,
    username: str,
    password: Optional[str],
    token: Optional[str],
    subscriber_id: Optional[str],
    dealer_id: Optional[str],
) -> None:
    """--token → reuse; stored keyring token → reuse; else prompt & sign in."""
    if token:
        client.use_token(token, subscriber_id=subscriber_id, dealer_id=dealer_id, username=username)
        return
    stored = await client.token_store.aget(username)
    if password is None and stored:
        client.use_token(stored, username=username)
        return
    if password is None:
        password = typer.prompt("Password", hide_input=True)
    await client.login(username, password)


def _gauge(percent: Optional[int]) -> Text:
    if percent is None:
        return Text("no reading", style="dim")
    bar = Text("█" * (percent // 5) + "░" * (20 - percent // 5))
    bar.stylize("green" if percent >= 10 else "bold red")
    bar.append(f" {percent}%")
    if percent < 10:
        bar.append("  LOW!", style="bold red")
    return bar


def _render_status(report: TankStatusReport, history: int) -> None:
    customer = report.customer
    lines = [f"Customer : {customer.customer_name or '?'}   (Acct {customer.account_num or '?'})"]
    if customer.address:
        addr = customer.address
        tail = ", ".join(x for x in (addr.city, addr.state) if x)
        parts = " ".join(p for p in (addr.line1, tail, addr.postal_code) if p)
        if parts:
            lines.append(f"Address  : {parts}")
    lines.append(f"Phone    : {customer.phone_number or 'Not Found'}")
    OUT.print(Panel("\n".join(lines), title="GREMLIN Tank Status", expand=False))

    if not report.tanks:
        OUT.print("[yellow]No tanks are associated with this account.[/yellow]")
        return
    for i, tank in enumerate(report.tanks):
        table = Table(
            title=f"[{i}] {tank.display_name}  (key={tank.key})",
            title_justify="left", show_header=False, box=None, expand=False,
        )
        table.add_row("Fill level", _gauge(tank.percent))
        if tank.volume_gallons is not None and tank.latest is not None:
            table.add_row(
                "Est. volume",
                f"~{round(tank.volume_gallons)} gallons (as of {tank.latest.reading_date.isoformat()})",
            )
        if tank.last_delivery:
            table.add_row("Last delivery", tank.last_delivery.isoformat())
        if tank.next_delivery and tank.next_delivery_active:
            table.add_row("Next delivery", tank.next_delivery.isoformat())
        if history > 0 and tank.levels:
            hist = Table(box=None, pad_edge=False, show_edge=False)
            hist.add_column("Date")
            hist.add_column("Percent", justify="right")
            hist.add_column("Gallons", justify="right")
            for level in tank.levels[:history]:
                hist.add_row(
                    level.reading_date.isoformat(),
                    f"{level.percent:.1f}%" if level.percent is not None else "—",
                    f"{round(level.volume)}" if level.volume is not None else "—",
                )
            table.add_row("Recent readings", hist)
        OUT.print(table)
        OUT.print()


def _auth_opts():
    return dict(
        username=typer.Option(..., "-u", "--username", help="GREMLIN app username"),
        password=typer.Option(
            None, "-p", "--password",
            help="Omit to be prompted (or to reuse a stored token)"),
        token=typer.Option(None, "--token", help="Reuse an x-access-token instead of logging in"),
        subscriber_id=typer.Option(
            None, "--subscriber-id", help="subscriberId (only useful with --token)"),
        dealer_id=typer.Option(
            None, "--dealer-id", help="dealerId (only useful with --token)"),
    )


async def _fetch_status(
    username: str,
    password: Optional[str],
    token: Optional[str],
    subscriber_id: Optional[str],
    dealer_id: Optional[str],
    days: Optional[int],
) -> TankStatusReport:
    async with _client() as client:
        await _authenticate(client, username, password, token, subscriber_id, dealer_id)
        return await client.get_tank_status(days=days)


async def _fetch_levels(
    username: str,
    password: Optional[str],
    token: Optional[str],
    subscriber_id: Optional[str],
    dealer_id: Optional[str],
    tank_key: str,
    start_date: Optional[str],
):
    async with _client() as client:
        await _authenticate(client, username, password, token, subscriber_id, dealer_id)
        return await client.get_tank_levels(tank_key, start_date=start_date)


async def _sign_in(username: str, password: str):
    async with _client() as client:
        await client.login(username, password)
        return client.username, client.subscriber_id, client.dealer_id


async def _logout(username: str) -> None:
    async with _client() as client:
        await client.token_store.aclear(username)


async def _fetch_catalogs():
    async with _client() as client:
        types = await client.get_monitor_types()
        geometries = await client.get_container_geometries()
        return types, geometries


async def _fetch_validation(
    serial: str,
    monitor_type: int,
    attempts: int,
    delay: float,
    username: str,
    password: Optional[str],
    token: Optional[str],
    subscriber_id: Optional[str],
    dealer_id: Optional[str],
) -> ValidateResult:
    async with _client() as client:
        await _authenticate(client, username, password, token, subscriber_id, dealer_id)
        return await client.wait_for_monitor(
            serial, monitor_type, attempts=attempts, delay=delay
        )


@app.command()
def status(
    days: Optional[int] = typer.Option(
        None, "--days",
        help="Bound each levels query to startDate = today - N (v5.9.5 app behavior)"),
    history: int = typer.Option(5, "--history", help="Reading rows per tank (0 hides)"),
    as_json: bool = typer.Option(False, "--json", help="Emit JSON instead of a report"),
    username: str = _auth_opts()["username"],
    password: Optional[str] = _auth_opts()["password"],
    token: Optional[str] = _auth_opts()["token"],
    subscriber_id: Optional[str] = _auth_opts()["subscriber_id"],
    dealer_id: Optional[str] = _auth_opts()["dealer_id"],
):
    """Customer + tank fill-level report."""
    try:
        report = asyncio.run(
            _fetch_status(username, password, token, subscriber_id, dealer_id, days)
        )
    except (AuthenticationError, GremlinAPIError) as exc:
        ERR.print(f"[red]error:[/red] {exc}")
        raise typer.Exit(1)
    if as_json:
        OUT.print_json(report.model_dump_json(by_alias=True, indent=2))
    else:
        _render_status(report, history)


@app.command()
def levels(
    tank_key: str = typer.Argument(..., help="Tank key from `status`"),
    days: Optional[int] = typer.Option(
        None, "--days", help="startDate = today - N (omit for unbounded history)"),
    as_json: bool = typer.Option(False, "--json"),
    username: str = _auth_opts()["username"],
    password: Optional[str] = _auth_opts()["password"],
    token: Optional[str] = _auth_opts()["token"],
    subscriber_id: Optional[str] = _auth_opts()["subscriber_id"],
    dealer_id: Optional[str] = _auth_opts()["dealer_id"],
):
    """Reading history for one tank (newest first, capped at 30)."""
    start = None
    if days and days > 0:
        start = (date.today() - timedelta(days=days)).isoformat()
    try:
        history = asyncio.run(
            _fetch_levels(
                username, password, token, subscriber_id, dealer_id, tank_key, start
            )
        )
    except (AuthenticationError, GremlinAPIError) as exc:
        ERR.print(f"[red]error:[/red] {exc}")
        raise typer.Exit(1)
    if as_json:
        rows = [_json.loads(lv.model_dump_json(by_alias=True)) for lv in history]
        OUT.print_json(_json.dumps(rows, indent=2))
        return
    table = Table(title=f"Levels for tank {tank_key}", title_justify="left")
    table.add_column("Date")
    table.add_column("Percent", justify="right")
    table.add_column("Gallons", justify="right")
    for level in history:
        table.add_row(
            level.reading_date.isoformat(),
            f"{level.percent:.1f}%" if level.percent is not None else "—",
            f"{round(level.volume)}" if level.volume is not None else "—",
        )
    OUT.print(table)


@app.command()
def login(
    username: str = typer.Argument(...),
    password: Optional[str] = typer.Option(None, "-p"),
):
    """Sign in and store the token in the OS keyring for later runs."""
    password = password or typer.prompt("Password", hide_input=True)
    try:
        signed_in, subscriber_id, dealer_id = asyncio.run(_sign_in(username, password))
        OUT.print(
            f"[green]Signed in[/green] as {signed_in} "
            f"(subscriberId={subscriber_id}, dealerId={dealer_id})."
        )
        OUT.print("Token stored in the OS keyring — future commands won't need the password.")
    except (AuthenticationError, GremlinAPIError) as exc:
        ERR.print(f"[red]error:[/red] {exc}")
        raise typer.Exit(1)


@app.command()
def logout(username: str = typer.Argument(...)):
    """Remove the stored token from the OS keyring."""
    asyncio.run(_logout(username))
    OUT.print(f"Removed stored token for {username!r} (if any).")


@app.command()
def catalogs(as_json: bool = typer.Option(False, "--json")):
    """Monitor types + tank geometry presets (constants/ams; no auth needed)."""
    try:
        types, geometries = asyncio.run(_fetch_catalogs())
    except GremlinAPIError as exc:
        ERR.print(f"[red]error:[/red] {exc}")
        raise typer.Exit(1)
    if as_json:
        rows = [_json.loads(t.model_dump_json(by_alias=True)) for t in types]
        OUT.print_json(_json.dumps(rows, indent=2))
        return
    table = Table(
        title=f"Monitor types ({len(types)}) — {len(geometries)} geometry presets",
        title_justify="left",
    )
    table.add_column("Key")
    table.add_column("Name")
    table.add_column("Model")
    for t in types:
        table.add_row(
            str(t.monitor_type_key),
            t.monitor_type_name or "—",
            t.monitor_type_description or "—",
        )
    OUT.print(table)


@app.command()
def validate(
    serial: str = typer.Argument(..., help="Monitor serial (back of the unit / barcode)"),
    monitor_type: int = typer.Option(1, "--type", help="MonitorTypeKey from `catalogs`"),
    attempts: int = typer.Option(10, "--attempts", help="Max validate calls (app: 10)"),
    delay: float = typer.Option(5.0, "--delay", help="Seconds between calls (app: 5)"),
    as_json: bool = typer.Option(False, "--json"),
    username: str = _auth_opts()["username"],
    password: Optional[str] = _auth_opts()["password"],
    token: Optional[str] = _auth_opts()["token"],
    subscriber_id: Optional[str] = _auth_opts()["subscriber_id"],
    dealer_id: Optional[str] = _auth_opts()["dealer_id"],
):
    """POST /tms/validate and poll until the server allows install to continue."""
    try:
        result = asyncio.run(
            _fetch_validation(
                serial, monitor_type, attempts, delay,
                username, password, token, subscriber_id, dealer_id,
            )
        )
    except (AuthenticationError, GremlinAPIError) as exc:
        ERR.print(f"[red]error:[/red] {exc}")
        raise typer.Exit(1)
    if as_json:
        OUT.print_json(result.model_dump_json(by_alias=True, indent=2))
        return
    if result.can_continue:
        OUT.print(f"[green]Monitor {serial} validated — you may continue the install.[/green]")
    else:
        msg = result.retry_message or result.continue_message or "not ready"
        OUT.print(f"[red]Monitor {serial} not ready:[/red] {msg}")
        raise typer.Exit(1)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
