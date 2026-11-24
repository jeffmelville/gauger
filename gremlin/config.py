"""Host presets and constants for the GREMLIN consumer API.

Every value here was recovered from the app bundles (see GREMLIN_API.md):
v5.1.5 plain-JS module 1087/1118/1190 and the v5.9.5 Hermes string table.
"""

from __future__ import annotations

from dataclasses import dataclass

DEFAULT_TIMEOUT = 20.0
TENANT_CODE = "5f668b7e-8901-4638-afbd-10379facf6f3"
USER_AGENT = "gremlin-tank-client/2.0"
DEVICE_AP = "http://192.168.4.1"
MONITOR_TYPE_TMS = "TMS"


@dataclass(frozen=True)
class Hosts:
    """The API's two bases, mirroring the app's two HTTP clients.

    ``consumer`` has no trailing slash and is joined with absolute paths
    (``/consumer/...``); ``catalogs`` keeps its trailing slash and is joined
    with the relative catalog paths (``constants/ams``), exactly like the
    v5.9.5 app does.
    """

    consumer: str
    catalogs: str = "https://tank-monitor.brite2.com/"
    device_ap: str = DEVICE_AP
    fallback_ingest_url: str = "http://monitors.angusenergy.net/"
    fallback_ingest_port: int = 344

    @staticmethod
    def current() -> "Hosts":
        """v5.9.5 app hosts (verified live Nov 2026)."""
        return Hosts(consumer="https://brite2.com")

    @staticmethod
    def legacy() -> "Hosts":
        """v5.1.5 app host — still served in parallel today."""
        return Hosts(consumer="https://support.paygo.net")
