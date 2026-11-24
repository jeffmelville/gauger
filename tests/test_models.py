"""Model contract tests: dates, JSON-in-JSON envelopes, app display rules."""

from __future__ import annotations

import json

from gremlin.models import (
    ConstantsResponse,
    Level,
    RecoverUsernameResult,
    Tank,
    TankStatus,
    date,
)


def test_level_parses_wire_date():
    level = Level.model_validate({"readingDate": "2026-11-21", "percent": 46.2, "volume": 554.4})
    assert level.reading_date == date(2026, 11, 21)
    assert level.percent == 46.2


def test_level_accepts_date_prefix():
    level = Level.model_validate({"readingDate": "2026-11-21T00:00:00"})
    assert level.reading_date == date(2026, 11, 21)


def test_level_round_trips_with_aliases():
    level = Level.model_validate({"readingDate": "2026-11-21", "percent": 1.0})
    dumped = json.loads(level.model_dump_json(by_alias=True))
    assert "readingDate" in dumped


def test_constants_row_decodes_json_strings():
    inner = [{"MonitorTypeKey": 1, "MonitorTypeName": "Heating Oil - WiFi"}]
    raw = {"result": [{"MonitorType": json.dumps(inner), "ContainerGeometry": "[]"}]}
    parsed = ConstantsResponse.model_validate(raw)
    assert parsed.monitor_types[0].monitor_type_key == 1
    assert parsed.monitor_types[0].monitor_type_name == "Heating Oil - WiFi"
    assert parsed.container_geometries == []


def test_tank_display_name_app_rule():
    assert Tank(key="7", name="1").display_name == "Tank #1"      # numeric → prefixed
    assert Tank(key="9", name="Garage").display_name == "Garage"  # non-numeric → kept
    assert Tank(key="9", name=None).display_name == "Tank #?"


def test_recover_username_parses_epoch_ms():
    result = RecoverUsernameResult.model_validate({
        "success": True,
        "msg": [{"username": "alice", "createdOn": 1668000000000}],
    })
    assert result.success
    record = result.msg[0]
    assert record.username == "alice"
    assert record.created_on is not None and record.created_on.year == 2022


def test_tank_status_next_delivery_rule():
    from datetime import timedelta

    past = date.today() - timedelta(days=10)
    tank = TankStatus(key="1", name="1", percent=None, next_delivery=past)
    assert tank.next_delivery_active is False  # app: hide stale next-delivery dates

    future = date.today() + timedelta(days=3)
    assert TankStatus(key="1", name="1", percent=None, next_delivery=future).next_delivery_active
