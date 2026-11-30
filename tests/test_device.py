"""Device-AP tests: HTML scraping and the TEKSettings/wifi bodies."""

from __future__ import annotations

import respx

from tests.conftest import DEVICE

SETUP_HTML = """<html><body>
<table><tr><td class="style23" align="left">00012345 </td></tr></table>
<select>
<option value="choose_from_list">Choose from list</option>
<option value="manually_entered">Manual</option>
<option value="HomeNet">HomeNet</option>
<option value="FBI Surveillance Van">FBI Surveillance Van</option>
</select></body></html>"""


@respx.mock
async def test_device_get_info_scrapes_serial_and_ssids(client):
    respx.get(f"{DEVICE}/").respond(200, text=SETUP_HTML)

    info = await client.device_get_info()

    assert info.monitor_serial == "12345"  # leading zeros stripped (app rule)
    assert info.ssids == ["HomeNet", "FBI Surveillance Van"]


@respx.mock
async def test_device_set_upload_endpoint_sends_tek_settings(client):
    client.tms_config = None  # force the fallback path
    route = respx.post(f"{DEVICE}/data?command=send").respond(200, text="")

    await client.device_set_upload_endpoint()

    body = respx.calls.last.request.content.decode()
    assert body == "TEKSettings={'SURL':'http://monitors.angusenergy.net/','SPORT':'344'}"
    assert route.called


@respx.mock
async def test_device_set_upload_endpoint_uses_tms_config(client):
    from gauger.models import TmsConfigResponse

    client.tms_config = TmsConfigResponse.model_validate(
        {"monitorAPI": {"url": "http://monitors.example/", "port": 999}})
    respx.post(f"{DEVICE}/data?command=send").respond(200, text="")

    await client.device_set_upload_endpoint()

    body = respx.calls.last.request.content.decode()
    assert body == "TEKSettings={'SURL':'http://monitors.example/','SPORT':'999'}"


@respx.mock
async def test_device_set_wifi_json_body(client):
    respx.post(f"{DEVICE}/config?command=wifi").respond(200, text="")

    await client.device_set_wifi("HomeNet", "wifipass")

    assert respx.calls.last.request.url == f"{DEVICE}/config?command=wifi"
    assert '"ssid":"HomeNet"' in respx.calls.last.request.content.decode().replace(" ", "")
