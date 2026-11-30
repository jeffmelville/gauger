"""Provisioning tests: server-driven validate polling + geometry install rules."""

from __future__ import annotations

import json

import httpx
import respx

from tests.conftest import CONSUMER, sign_in_payload


@respx.mock
async def test_validate_poll_driven_by_can_retry(client):
    respx.post(f"{CONSUMER}/consumer/signIn").respond(json=sign_in_payload())
    route = respx.post(f"{CONSUMER}/tms/validate")
    # verified live shape: the SERVER decides when to retry
    route.side_effect = [
        httpx.Response(200, json={"canContinue": False, "canRetry": True,
                                  "retryMessage": "check again"}),
        httpx.Response(200, json={"canContinue": False, "canRetry": True,
                                  "retryMessage": "still checking"}),
        httpx.Response(200, json={"canContinue": True, "continueMessage": "Ready to proceed",
                                  "canRetry": False}),
    ]

    await client.sign_in("alice", "pw")
    result = await client.wait_for_monitor("00012345", 1, attempts=10, delay=0)

    assert result.can_continue is True
    assert route.call_count == 3


@respx.mock
async def test_validate_stops_when_not_retryable(client):
    respx.post(f"{CONSUMER}/consumer/signIn").respond(json=sign_in_payload())
    route = respx.post(f"{CONSUMER}/tms/validate").respond(
        json={"canContinue": False, "canRetry": False,
              "continueMessage": "There was an error, please try again"})

    await client.sign_in("alice", "pw")
    result = await client.wait_for_monitor("00012345", 1, attempts=10, delay=0)

    assert result.can_continue is False
    assert route.call_count == 1  # server said don't retry → we don't


@respx.mock
async def test_map_monitor_body_shape(client):
    respx.post(f"{CONSUMER}/consumer/signIn").respond(json=sign_in_payload())
    route = respx.post(f"{CONSUMER}/api/subscribers/12345/containers/7/monitors").respond(json={})

    await client.sign_in("alice", "pw")
    await client.map_monitor_to_tank(7, "00012345")

    body = json.loads(respx.calls.last.request.content)
    assert body == {"serialNumber": "00012345", "type": "TMS"}


@respx.mock
async def test_install_geometry_location_rule(client):
    respx.post(f"{CONSUMER}/consumer/signIn").respond(json=sign_in_payload())

    # monitor_type 2 ∉ {1, 6} → app forces locationId=2, antennaTypeId=2
    route2 = respx.put(f"{CONSUMER}/api/subscribers/12345/containers/7/monitors").respond(json={})
    await client.sign_in("alice", "pw")
    await client.install_geometry(
        7, shape_id=4, height=60, width=72, length=150, sensor_offset=0,
        outlet_height=6, safe_capacity=275, monitor_type=2, multiplier=1,
        container_geometry_key=123,
    )
    body = json.loads(respx.calls.last.request.content)
    assert body["locationId"] == 2 and body["monitorAntennaTypeId"] == 2
    assert body["containerGeometryKey"] == 123

    # monitor_type 1 ∈ {1, 6} → defaults kept
    await client.install_geometry(
        7, shape_id=4, height=60, width=72, length=150, sensor_offset=0,
        outlet_height=6, safe_capacity=275, monitor_type=1, multiplier=1,
        container_geometry_key=123, location_id=1, antenna_type_id=1,
    )
    body = json.loads(respx.calls.last.request.content)
    assert body["locationId"] == 1 and body["monitorAntennaTypeId"] == 1
