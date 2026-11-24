"""Auth flow tests: token injection, 401 re-login replay, failure paths."""

from __future__ import annotations

import httpx
import respx

from gremlin.exceptions import AuthenticationError
from tests.conftest import CONSUMER, consumer_data_payload, sign_in_payload


@respx.mock
def test_sign_in_stores_and_injects_token(client):
    respx.post(f"{CONSUMER}/consumer/signIn").respond(json=sign_in_payload())
    route = respx.get(f"{CONSUMER}/consumer/api").respond(json=consumer_data_payload())

    client.sign_in("alice", "pw")
    data = client.get_consumer_data()

    assert data.customer_name == "Jane Doe"
    assert client.subscriber_id == 12345
    assert client.dealer_id == 678
    assert route.called
    assert "x-access-token" in respx.calls.last.request.headers
    assert respx.calls.last.request.headers["x-access-token"] == "tok-abc123"


@respx.mock
def test_401_triggers_relogin_and_replays_request(client):
    sign_in = respx.post(f"{CONSUMER}/consumer/signIn").respond(json=sign_in_payload())
    api_route = respx.get(f"{CONSUMER}/consumer/api")
    api_route.side_effect = [
        httpx.Response(401, json={"msg": "You are not authorized to access this content."}),
        httpx.Response(200, json=consumer_data_payload()),
    ]

    client.sign_in("alice", "pw")          # first login (signIn #1)
    data = client.get_consumer_data()      # 401 → re-signIn (#2) → replay → 200

    assert data.customer_name == "Jane Doe"
    assert sign_in.call_count == 2
    assert api_route.call_count == 2       # original + replay


@respx.mock
def test_401_without_credentials_raises(client):
    # token injected via use_token (transient), no credentials for re-login
    respx.get(f"{CONSUMER}/consumer/api").respond(
        status_code=401, json={"msg": "You are not authorized to access this content."})

    client.use_token("tok-stale", subscriber_id=12345)
    try:
        client.get_consumer_data()
    except AuthenticationError as exc:
        assert "not authorized" in str(exc)
    else:
        raise AssertionError("expected AuthenticationError")


@respx.mock
def test_bad_credentials_raise_clean_401(client):
    respx.post(f"{CONSUMER}/consumer/signIn").respond(
        status_code=401, json={"msg": "Invalid username or password."})

    try:
        client.sign_in("alice", "wrong")
    except AuthenticationError as exc:
        assert str(exc) == "Invalid username or password."
        assert exc.status == 401
    else:
        raise AssertionError("expected AuthenticationError")


@respx.mock
def test_login_fetches_tms_config(client):
    respx.post(f"{CONSUMER}/consumer/signIn").respond(json=sign_in_payload())
    respx.get(f"{CONSUMER}/tms/config").respond(
        json={"monitorAPI": {"url": "http://monitors.angusenergy.net/", "port": 344}})

    client.login("alice", "pw")
    assert client.tms_config.monitor_api.url == "http://monitors.angusenergy.net/"
    assert client.tms_config.monitor_api.port == 344
