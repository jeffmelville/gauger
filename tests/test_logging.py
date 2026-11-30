"""HTTP debug logging must never expose request or response bodies."""

from __future__ import annotations

import logging

import pytest
import respx
from tests.conftest import CONSUMER, sign_in_payload

PASSWORD = "Very-Secret-Password-123!"
TOKEN = "tok-sensitive-value"


@pytest.mark.asyncio
@respx.mock
async def test_auth_bodies_are_redacted_from_debug_logs(client, caplog):
    """Passwords and tokens never reach DEBUG logs."""
    payload = sign_in_payload()
    payload["token"] = TOKEN
    route = respx.post(f"{CONSUMER}/consumer/signIn").respond(json=payload)

    with caplog.at_level(logging.DEBUG, logger="gauger.transport"):
        response = await client._consumer.post(
            "/consumer/signIn",
            json={"username": "alice", "password": PASSWORD},
        )

    assert route.called
    assert response.status_code == 200
    assert PASSWORD not in caplog.text
    assert TOKEN not in caplog.text
    assert "bytes redacted" in caplog.text
    assert "/consumer/signIn" in caplog.text
