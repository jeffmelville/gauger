"""Shared fixtures: a keyring-free async client + live-verified wire payloads."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest_asyncio

from gauger import GremlinClient

CONSUMER = "https://brite2.com"
CATALOGS = "https://tank-monitor.brite2.com/"
DEVICE = "http://192.168.4.1"


@pytest_asyncio.fixture
async def client():
    c = GremlinClient(use_keyring=False)
    try:
        yield c
    finally:
        await c.close()


def sign_in_payload(username="alice"):
    return {
        "token": "tok-abc123",
        "user": {
            "subscriberId": 12345,
            "dealerId": 678,
            "username": username,
            "email": "alice@example.com",
        },
    }


def consumer_data_payload():
    # keys and numeric names arrive as JSON NUMBERS on the live wire
    return {
        "customerName": "Jane Doe",
        "accountNum": "A-99",
        "address": {"line1": "1 Oil Ln", "city": "Anytown", "state": "NY", "postalCode": "12345"},
        "phoneNumber": "5551234567",
        "tanks": [
            {"key": 16618, "name": 1, "lastDeliveryDate": "2026-10-12",
             "nextDeliveryDate": "2026-11-29"},
            {"key": 17001, "name": "Garage", "lastDeliveryDate": None, "nextDeliveryDate": None},
        ],
    }


def levels_payload(count=3):
    """Unordered on purpose: proves the client sorts newest-first.

    The NEWEST row is 2026-11-20 with percent 40.0 / volume 500.0.
    """
    base = date(2026, 11, 20)
    rows = [
        {"readingDate": (base - timedelta(days=i)).isoformat(),
         "percent": 40.0 + i, "volume": 500.0 + i}
        for i in range(count)
    ]
    rows.reverse()
    return {"levels": rows}


def constants_payload():
    monitor_types = [{"MonitorTypeKey": 1, "MonitorTypeName": "Heating Oil - WiFi",
                      "MonitorTypeDescription": "750",
                      "MonitorTypeImageURL": "https://example.invalid/750.jpg"}]
    geometries = [{"ContainerGeometryKey": 10, "ContainerShapeKey": 4,
                   "ContainerShapeName": "Rectangular", "Title": "275 Horizontal",
                   "Preset": True, "Multiplier": None, "Height": 60, "Width": 72,
                   "Length": 150, "SafeCapacity": 275, "SensorOffset": 0, "OutletHeight": 6}]
    # both columns are JSON-encoded STRINGS (the API's odd envelope)
    return {"result": [{"MonitorType": json.dumps(monitor_types),
                        "ContainerGeometry": json.dumps(geometries)}]}


def multipliers_payload():
    entries = [{"ContainerGeometryMultiplierKey": 1, "ContainerGeometryKey": 10,
                "ContainerGeometryMultiplier": 1, "Height": 52.0, "Width": 26.0, "Length": 52.0}]
    return {"result": [{"ContainerGeometry": json.dumps(entries)}]}
