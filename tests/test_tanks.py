"""Tank status tests: sorting, 30-entry cap, percent clamp, startDate param."""

from __future__ import annotations

from datetime import date

import respx

from tests.conftest import CONSUMER, consumer_data_payload, levels_payload


@respx.mock
async def test_levels_sorted_newest_first(client):
    respx.get(f"{CONSUMER}/consumer/api/tanks/7/levels").respond(json=levels_payload(3))

    levels = await client.get_tank_levels("7")

    assert [lv.reading_date for lv in levels] == sorted(
        (lv.reading_date for lv in levels), reverse=True)
    assert levels[0].reading_date == date(2026, 11, 20)  # newest first


@respx.mock
async def test_levels_capped_at_30(client):
    respx.get(f"{CONSUMER}/consumer/api/tanks/7/levels").respond(json=levels_payload(35))

    levels = await client.get_tank_levels("7")

    assert len(levels) == 30  # app rule (module 1488)


@respx.mock
async def test_get_tank_status_mirrors_app_rules(client):
    respx.get(f"{CONSUMER}/consumer/api").respond(json=consumer_data_payload())
    respx.get(f"{CONSUMER}/consumer/api/tanks/16618/levels").respond(json=levels_payload(3))
    respx.get(f"{CONSUMER}/consumer/api/tanks/17001/levels").respond(json={"levels": []})

    report = await client.get_tank_status()

    assert report.customer.customer_name == "Jane Doe"
    assert len(report.tanks) == 2

    tank1, tank2 = report.tanks
    assert tank1.key == "16618"                      # int key coerced to opaque string
    assert tank1.display_name == "Tank #1"          # numeric name → prefixed (app rule)
    assert tank1.percent == 40                       # newest level (2026-11-20): floor(40.0)
    assert tank1.latest.volume == 500.0
    assert tank2.display_name == "Garage"
    assert tank2.percent is None                     # no readings → no level


@respx.mock
async def test_percent_clamped_to_0_100(client):
    respx.get(f"{CONSUMER}/consumer/api").respond(json=consumer_data_payload())
    respx.get(f"{CONSUMER}/consumer/api/tanks/16618/levels").respond(
        json={"levels": [{"readingDate": "2026-11-20", "percent": 250.0}]})
    respx.get(f"{CONSUMER}/consumer/api/tanks/17001/levels").respond(
        json={"levels": [{"readingDate": "2026-11-20", "percent": -5.0}]})

    report = await client.get_tank_status()

    assert report.tanks[0].percent == 100           # floor(clamp(250 → 100))
    assert report.tanks[1].percent == 0              # floor(clamp(-5 → 0))


@respx.mock
async def test_levels_start_date_param_sent(client):
    route = respx.get(f"{CONSUMER}/consumer/api/tanks/7/levels").respond(json=levels_payload(2))

    await client.get_tank_levels("7", start_date="2026-11-01")

    assert "startDate=2026-11-01" in str(respx.calls.last.request.url)


@respx.mock
async def test_days_window_computes_start_date(client):
    respx.get(f"{CONSUMER}/consumer/api").respond(json=consumer_data_payload())
    respx.get(f"{CONSUMER}/consumer/api/tanks/16618/levels").respond(json=levels_payload(2))
    respx.get(f"{CONSUMER}/consumer/api/tanks/17001/levels").respond(json={"levels": []})

    await client.get_tank_status(days=30)

    url = str(respx.calls.last.request.url)
    assert "startDate=" in url  # v5.9.5 app behavior: bounded levels query
