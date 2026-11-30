"""Auth flow tests: token injection, 401 re-login replay, failure paths."""

from __future__ import annotations

import asyncio

import httpx
import respx

from gauger.exceptions import AuthenticationError
from tests.conftest import CONSUMER, consumer_data_payload, sign_in_payload


@respx.mock
async def test_sign_in_stores_and_injects_token(client):
    respx.post(f"{CONSUMER}/consumer/signIn").respond(json=sign_in_payload())
    route = respx.get(f"{CONSUMER}/consumer/api").respond(json=consumer_data_payload())

    await client.sign_in("alice", "pw")
    data = await client.get_consumer_data()

    assert data.customer_name == "Jane Doe"
    assert client.subscriber_id == 12345
    assert client.dealer_id == 678
    assert route.called
    assert "x-access-token" in respx.calls.last.request.headers
    assert respx.calls.last.request.headers["x-access-token"] == "tok-abc123"


@respx.mock
async def test_401_triggers_relogin_and_replays_request(client):
    sign_in = respx.post(f"{CONSUMER}/consumer/signIn").respond(json=sign_in_payload())
    api_route = respx.get(f"{CONSUMER}/consumer/api")
    api_route.side_effect = [
        httpx.Response(401, json={"msg": "You are not authorized to access this content."}),
        httpx.Response(200, json=consumer_data_payload()),
    ]

    await client.sign_in("alice", "pw")          # first login (signIn #1)
    data = await client.get_consumer_data()      # 401 → re-signIn (#2) → replay → 200

    assert data.customer_name == "Jane Doe"
    assert sign_in.call_count == 2
    assert api_route.call_count == 2       # original + replay


@respx.mock
async def test_concurrent_401s_share_one_relogin(client):
    sign_in = respx.post(f"{CONSUMER}/consumer/signIn").respond(json=sign_in_payload())
    api_route = respx.get(f"{CONSUMER}/consumer/api")
    api_route.side_effect = [
        httpx.Response(401, json={"msg": "expired"}),
        httpx.Response(401, json={"msg": "expired"}),
        httpx.Response(200, json=consumer_data_payload()),
        httpx.Response(200, json=consumer_data_payload()),
    ]

    await client.sign_in("alice", "pw")
    first, second = await asyncio.gather(
        client.get_consumer_data(), client.get_consumer_data()
    )

    assert first.customer_name == second.customer_name == "Jane Doe"
    assert sign_in.call_count == 2
    assert api_route.call_count == 4


@respx.mock
async def test_failed_relogin_does_not_recurse(client):
    sign_in = respx.post(f"{CONSUMER}/consumer/signIn")
    sign_in.side_effect = [
        httpx.Response(200, json=sign_in_payload()),
        httpx.Response(401, json={"msg": "Invalid username or password."}),
    ]
    respx.get(f"{CONSUMER}/consumer/api").respond(
        status_code=401, json={"msg": "expired token"}
    )

    await client.sign_in("alice", "pw")
    try:
        await client.get_consumer_data()
    except AuthenticationError as exc:
        assert "Invalid username or password." in str(exc)
    else:
        raise AssertionError("expected AuthenticationError")

    assert sign_in.call_count == 2  # original sign-in + one failed refresh


@respx.mock
async def test_401_without_credentials_raises(client):
    # token injected via use_token (transient), no credentials for re-login
    respx.get(f"{CONSUMER}/consumer/api").respond(
        status_code=401, json={"msg": "You are not authorized to access this content."})

    client.use_token("tok-stale", subscriber_id=12345)
    try:
        await client.get_consumer_data()
    except AuthenticationError as exc:
        assert "not authorized" in str(exc)
    else:
        raise AssertionError("expected AuthenticationError")


@respx.mock
async def test_bad_credentials_raise_clean_401(client):
    respx.post(f"{CONSUMER}/consumer/signIn").respond(
        status_code=401, json={"msg": "Invalid username or password."})

    try:
        await client.sign_in("alice", "wrong")
    except AuthenticationError as exc:
        assert str(exc) == "Invalid username or password."
        assert exc.status == 401
    else:
        raise AssertionError("expected AuthenticationError")


@respx.mock
async def test_login_fetches_tms_config(client):
    respx.post(f"{CONSUMER}/consumer/signIn").respond(json=sign_in_payload())
    respx.get(f"{CONSUMER}/tms/config").respond(
        json={"monitorAPI": {"url": "http://monitors.angusenergy.net/", "port": 344}})

    await client.login("alice", "pw")
    assert client.tms_config.monitor_api.url == "http://monitors.angusenergy.net/"
    assert client.tms_config.monitor_api.port == 344


@respx.mock
async def test_login_retries_transport_errors(client):
    sign_in = respx.post(f"{CONSUMER}/consumer/signIn")
    sign_in.side_effect = [
        httpx.ConnectError("temporary network failure"),
        httpx.Response(200, json=sign_in_payload()),
    ]
    respx.get(f"{CONSUMER}/tms/config").respond(
        json={"monitorAPI": {"url": "http://monitors.angusenergy.net/", "port": 344}})

    await client.login("alice", "pw", max_attempts=2)

    assert sign_in.call_count == 2


@respx.mock
async def test_login_does_not_retry_bad_credentials(client):
    sign_in = respx.post(f"{CONSUMER}/consumer/signIn").respond(
        status_code=401, json={"msg": "Invalid username or password."})

    try:
        await client.login("alice", "wrong", max_attempts=5)
    except AuthenticationError:
        pass
    else:
        raise AssertionError("expected AuthenticationError")

    assert sign_in.call_count == 1
