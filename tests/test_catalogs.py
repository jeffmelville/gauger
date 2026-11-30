"""Catalog tests: the two hosts and the JSON-in-JSON envelopes."""

from __future__ import annotations

import respx

from tests.conftest import CATALOGS, constants_payload, multipliers_payload


@respx.mock
async def test_constants_from_catalogs_host(client):
    route = respx.get(f"{CATALOGS}constants/ams").respond(json=constants_payload())

    types = await client.get_monitor_types()

    assert route.called
    assert types[0].monitor_type_key == 1
    assert types[0].monitor_type_name == "Heating Oil - WiFi"
    assert types[0].monitor_type_description == "750"
    geometries = await client.get_container_geometries()
    assert geometries[0].title == "275 Horizontal"
    assert geometries[0].safe_capacity == 275


@respx.mock
async def test_multipliers_from_catalogs_host(client):
    route = respx.get(f"{CATALOGS}constant/multipliers").respond(json=multipliers_payload())

    entries = await client.get_multipliers()

    assert route.called
    assert entries[0].container_geometry_key == 10
    assert entries[0].container_geometry_multiplier == 1


@respx.mock
async def test_catalogs_requests_carry_no_token(client):
    respx.get(f"{CATALOGS}constants/ams").respond(json=constants_payload())

    await client.get_constants()  # never signed in

    assert "x-access-token" not in respx.calls.last.request.headers
