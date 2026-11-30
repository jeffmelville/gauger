"""CLI smoke tests: sync Typer commands bridge through one event loop."""

from __future__ import annotations

import respx
from typer.testing import CliRunner

from gauger.cli import app
from tests.conftest import CATALOGS, CONSUMER, constants_payload, consumer_data_payload

runner = CliRunner()


@respx.mock
def test_cli_catalogs_json():
    respx.get(f"{CATALOGS}constants/ams").respond(json=constants_payload())

    result = runner.invoke(app, ["--no-keyring", "catalogs", "--json"])

    assert result.exit_code == 0, result.output
    assert "Heating Oil - WiFi" in result.output


@respx.mock
def test_cli_status_with_token_json():
    respx.get(f"{CONSUMER}/consumer/api").respond(json=consumer_data_payload())
    respx.get(f"{CONSUMER}/consumer/api/tanks/16618/levels").respond(
        json={"levels": [{"readingDate": "2026-11-20", "percent": 40.0, "volume": 500.0}]}
    )
    respx.get(f"{CONSUMER}/consumer/api/tanks/17001/levels").respond(json={"levels": []})

    result = runner.invoke(
        app,
        ["--no-keyring", "status", "-u", "alice", "--token", "tok", "--json"],
    )

    assert result.exit_code == 0, result.output
    assert '"customerName": "Jane Doe"' in result.output


@respx.mock
def test_cli_validate_polling_json():
    respx.post(f"{CONSUMER}/tms/validate").respond(
        json={"canContinue": True, "canRetry": False, "continueMessage": "Ready"}
    )

    result = runner.invoke(
        app,
        [
            "--no-keyring", "validate", "00012345",
            "-u", "alice", "--token", "tok", "--json",
        ],
    )

    assert result.exit_code == 0, result.output
    assert '"canContinue": true' in result.output


def test_cli_logout():
    result = runner.invoke(app, ["--no-keyring", "logout", "alice"])

    assert result.exit_code == 0, result.output
    assert "Removed stored token" in result.output
