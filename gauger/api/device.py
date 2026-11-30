"""Local device provisioning over the monitor's WiFi AP (http://192.168.4.1).

The GREMLIN monitor in setup mode hosts an AP with a small config server.
Timeouts mirror the app (module 1190): GET 30 s, POST 5 s.
"""

from __future__ import annotations

import re
from typing import List, Optional

import httpx

from ..config import DEVICE_AP, USER_AGENT
from ..models import DeviceInfo
from ..transport import api_text

_SERIAL_RE = re.compile(r'<td class="style23" align="left">\s*(\d+)\s*</td>')
_SSID_RE = re.compile(r'<option value="(.*?)">')
_SSID_EXCLUDE = ("choose_from_list", "manually_entered")


class DeviceAPI:
    """The only place in the client that scrapes HTML (two fixed patterns)."""

    async def device_get_info(
        self, base: str = DEVICE_AP, timeout: float = 30.0
    ) -> DeviceInfo:
        """GET the setup page → {monitor_serial, ssids} (app module 1190)."""
        async with httpx.AsyncClient(
            base_url=base, timeout=timeout, headers={"User-Agent": USER_AGENT}
        ) as client:
            response = await client.get("")
            html = api_text(response)
        serial_match = _SERIAL_RE.search(html)
        serial = serial_match.group(1).lstrip("0") if serial_match else ""
        ssids: List[str] = [s for s in _SSID_RE.findall(html) if s not in _SSID_EXCLUDE]
        return DeviceInfo(monitor_serial=serial, ssids=ssids)

    async def device_set_upload_endpoint(
        self,
        url: Optional[str] = None,
        port: Optional[int] = None,
        base: str = DEVICE_AP,
        timeout: float = 5.0,
    ) -> None:
        """POST /data?command=send — TEKSettings={'SURL':…,'SPORT':…}.

        Defaults come from /tms/config; the v5.9.5 fallback is
        http://monitors.angusenergy.net : 344 (v5.1.5 used monitors.paygo.net).
        The body is a plain string, not JSON — exactly like the app.
        """
        endpoint = self.tms_config.monitor_api if self.tms_config else None
        surl = url or (endpoint.url if endpoint and endpoint.url else self.hosts.fallback_ingest_url)
        sport = (
            port
            if port is not None
            else (endpoint.port if endpoint and endpoint.port is not None
                  else self.hosts.fallback_ingest_port)
        )
        body = "TEKSettings={'SURL':'%s','SPORT':'%s'}" % (surl, sport)
        async with httpx.AsyncClient(
            base_url=base, timeout=timeout, headers={"User-Agent": USER_AGENT}
        ) as client:
            await client.post(
                "data?command=send", content=body, headers={"Content-Type": "text/plain"}
            )

    async def device_set_wifi(
        self, ssid: str, password: str, base: str = DEVICE_AP, timeout: float = 5.0
    ) -> None:
        """POST /config?command=wifi — {ssid, password} (app modules 1189/1190)."""
        async with httpx.AsyncClient(
            base_url=base, timeout=timeout, headers={"User-Agent": USER_AGENT}
        ) as client:
            await client.post("config?command=wifi", json={"ssid": ssid, "password": password})
