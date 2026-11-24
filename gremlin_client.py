#!/usr/bin/env python3
"""
gremlin_client.py — Reference client for the Angus Energy "GREMLIN Tank Monitoring"
consumer API.

Reverse-engineered from the Android app v5.1.5 (com.angusenergy.GremlinTankMonitoring)
and cross-checked against v5.9.5 (which moved the base URL to https://brite2.com and
the constants catalogs to https://tank-monitor.brite2.com — see GREMLIN_API.md §11).
See GREMLIN_API.md for the full endpoint reference.

Supports:
  * logging in (POST /consumer/signIn, x-access-token auth)
  * querying tank status (GET /consumer/api + /consumer/api/tanks/{key}/levels)
  * optional extras: dealer logo/contacts, account management, monitor
    provisioning helpers, constants catalogs, and the local
    device-provisioning endpoints.

Uses only the Python standard library (urllib), so it runs anywhere.

Examples
--------
    # Interactive: prompts for the password
    python gremlin_client.py -u myuser

    # One shot, human-readable report
    python gremlin_client.py -u myuser -p mypass

    # Machine-readable output (for scripts / cron / Home Assistant)
    python gremlin_client.py -u myuser -p mypass --json

    # Full debug logging of every HTTP request/response
    python gremlin_client.py -u myuser -p mypass -v

    # Reuse a token captured earlier (skip login)
    python gremlin_client.py --token <token> --subscriber-id 12345 --dealer-id 678

    # Legacy host (also still live)
    python gremlin_client.py -u myuser --base-url https://support.paygo.net
"""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import re
import ssl
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# Constants discovered in the app bundles
# ---------------------------------------------------------------------------

DEFAULT_BASE_URL = "https://brite2.com"                 # v5.9.5 axios baseURL (string table)
LEGACY_BASE_URL = "https://support.paygo.net"          # v5.1.5 baseURL — still live in parallel
CONSTANTS_URL = "https://tank-monitor.brite2.com/constants/ams"       # v5.9.5 (verified live)
MULTIPLIERS_URL = "https://tank-monitor.brite2.com/constant/multipliers"  # v5.9.5 (verified live)
TENANT_CODE = "5f668b7e-8901-4638-afbd-10379facf6f3"    # hardcoded `code` (both versions)
DEVICE_AP = "http://192.168.4.1"                        # monitor setup AP (both versions)
FALLBACK_INGEST_URL = "http://monitors.angusenergy.net"  # v5.9.5 device fallback (from /tms/config)
FALLBACK_INGEST_PORT = 344
USER_AGENT = "GREMLIN-reference-client/1.0 (reverse-engineered API)"

LOG = logging.getLogger("gremlin")

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class GremlinAPIError(Exception):
    """Error returned by the GREMLIN API (mirrors the app's {message, data, status})."""

    def __init__(self, message: str, status: Optional[int] = None, data: Any = None):
        super().__init__(message)
        self.status = status
        self.data = data


class AuthenticationError(GremlinAPIError):
    """401 from the API — invalid credentials or expired token."""


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class TankReading:
    """One tank level reading (item of GET /consumer/api/tanks/{key}/levels)."""

    reading_date: str          # "YYYY-MM-DD"
    percent: Optional[float]   # 0-100 fill fraction
    volume: Optional[float]    # estimated gallons (app rounds for display)
    extra: Dict[str, Any] = field(default_factory=dict)


@dataclass
class TankStatus:
    """App-style tank snapshot (dashboard data model, module 1488)."""

    key: str
    name: str
    percent: Optional[int]              # floor(clamp(percent,0,100)); None = no reading
    latest: Optional[TankReading]      # newest reading (current status)
    levels: List[TankReading]           # newest-first, capped at 30 (like the app)
    last_delivery_date: Optional[str]   # "YYYY-MM-DD" or None
    next_delivery_date: Optional[str]   # "YYYY-MM-DD" or None


@dataclass
class Session:
    token: str
    subscriber_id: Any
    dealer_id: Any
    username: Optional[str] = None
    email: Optional[str] = None


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class GremlinClient:
    """Minimal reference client for the GREMLIN consumer API.

    Every method maps 1:1 onto an endpoint documented in GREMLIN_API.md.
    All requests are logged at DEBUG level; errors are logged at WARNING.
    """

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 20.0,
        verify_tls: bool = True,
        log: Optional[logging.Logger] = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session: Optional[Session] = None
        self.monitor_endpoint: Optional[Dict[str, Any]] = None
        self._log = log or LOG
        self._ssl_ctx = ssl.create_default_context()
        if not verify_tls:
            self._ssl_ctx.check_hostname = False
            self._ssl_ctx.verify_mode = ssl.CERT_NONE

    # -- low-level transport ------------------------------------------------

    def _request(
        self,
        method: str,
        url: str,
        body: Optional[Any] = None,
        headers: Optional[Dict[str, str]] = None,
        auth: bool = False,
        timeout: Optional[float] = None,
    ) -> Any:
        """Perform one HTTP request; return parsed JSON (or raw text)."""
        hdrs = {
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        data: Optional[bytes] = None
        if body is not None:
            if isinstance(body, (dict, list)):
                data = json.dumps(body).encode("utf-8")
                hdrs["Content-Type"] = "application/json"
            else:  # plain string body (used by the device TEKSettings call)
                data = body.encode("utf-8") if isinstance(body, str) else body

        if auth:
            if not (self.session and self.session.token):
                raise AuthenticationError("Not logged in (no x-access-token available)")
            hdrs["x-access-token"] = self.session.token
        if headers:
            hdrs.update(headers)

        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        effective_timeout = self.timeout if timeout is None else timeout

        self._log.debug("--> %s %s", method, url)
        if data:
            self._log.debug("    body: %s", data[:500].decode("utf-8", "replace"))
        if auth:
            self._log.debug("    x-access-token: %s…", self.session.token[:12])

        try:
            with urllib.request.urlopen(req, timeout=effective_timeout, context=self._ssl_ctx) as resp:
                raw = resp.read()
                status = resp.status
        except urllib.error.HTTPError as e:
            raw = e.read()
            status = e.code
        except urllib.error.URLError as e:
            raise GremlinAPIError(f"Network error calling {url}: {e.reason}") from e

        text = raw.decode("utf-8", "replace")
        self._log.debug("<-- %s %s (%d bytes)", status, url, len(raw))
        if text:
            self._log.debug("    resp: %s", text[:500].replace("\n", " "))

        parsed: Any = None
        if text:
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = text

        if status >= 400:
            msg = None
            if isinstance(parsed, dict):
                msg = parsed.get("msg") or parsed.get("error") or parsed.get("message")
            if status == 401:
                raise AuthenticationError(msg or "Unauthorized (invalid credentials/token)", status, parsed)
            raise GremlinAPIError(msg or f"HTTP {status}", status, parsed)

        return parsed

    def _get(self, path: str, auth: bool = True, **kw: Any) -> Any:
        url = path if path.startswith("http") else self.base_url + path
        return self._request("GET", url, auth=auth, **kw)

    def _post(self, path: str, body: Optional[Any] = None, auth: bool = True, **kw: Any) -> Any:
        url = path if path.startswith("http") else self.base_url + path
        return self._request("POST", url, body=body, auth=auth, **kw)

    def _put(self, path: str, body: Optional[Any] = None, auth: bool = True, **kw: Any) -> Any:
        url = path if path.startswith("http") else self.base_url + path
        return self._request("PUT", url, body=body, auth=auth, **kw)

    # -- authentication -------------------------------------------------------

    def sign_in(self, username: str, password: str) -> Session:
        """POST /consumer/signIn — returns token + user identity (module 1510)."""
        self._log.info("Signing in as %s", username)
        data = self._post("/consumer/signIn", {"username": username, "password": password}, auth=False)
        if not isinstance(data, dict):
            raise GremlinAPIError("Unexpected sign-in response type", data=data)
        token = data.get("token")
        user = data.get("user") or {}
        if not token:
            raise AuthenticationError("Sign-in response contained no token", data=data)
        self.session = Session(
            token=token,
            subscriber_id=user.get("subscriberId"),
            dealer_id=user.get("dealerId"),
            username=user.get("username") or username,
            email=user.get("email"),
        )
        self._log.info(
            "Signed in: subscriberId=%s dealerId=%s email=%s",
            self.session.subscriber_id, self.session.dealer_id, self.session.email,
        )
        return self.session

    def login(self, username: str, password: str, max_retries: int = 3) -> Session:
        """App-style login: sign-in plus GET /tms/config.

        The v5.1.5 app (module 1510) also fetched a constants catalog and
        retried up to 5 times; the catalog then lived on a host that later
        died (v5.9.5 moved it to tank-monitor.brite2.com). This client only
        retries on transport errors and skips the catalog.
        """
        last_err: Optional[Exception] = None
        for attempt in range(1, max_retries + 1):
            try:
                session = self.sign_in(username, password)
                self.get_tms_config()
                return session
            except AuthenticationError:
                raise  # wrong credentials: do not retry
            except GremlinAPIError as e:
                last_err = e
                self._log.warning("Login attempt %d/%d failed: %s", attempt, max_retries, e)
        raise GremlinAPIError(f"Login failed after {max_retries} attempts: {last_err}")

    def use_token(self, token: str, subscriber_id: Any, dealer_id: Any = None,
                  username: Optional[str] = None) -> Session:
        """Skip login and reuse a cached token (AsyncStorage 'access' equivalent)."""
        self.session = Session(token=token, subscriber_id=subscriber_id,
                               dealer_id=dealer_id, username=username)
        return self.session

    # -- core: tank status (module 1488) --------------------------------------

    def get_tms_config(self) -> Dict[str, Any]:
        """GET /tms/config — the monitor ingest endpoint (SURL/SPORT).

        Verified live: {"monitorAPI": {"url": "http://monitors.angusenergy.net/", "port": 344}}
        """
        data = self._get("/tms/config", auth=False)
        self.monitor_endpoint = (data or {}).get("monitorAPI") or {}
        self._log.info("Monitor ingest endpoint: %s:%s",
                       self.monitor_endpoint.get("url"), self.monitor_endpoint.get("port"))
        return data

    def get_consumer_data(self) -> Dict[str, Any]:
        """GET /consumer/api — customer record + tank list (requires login)."""
        return self._get("/consumer/api")

    def get_tank_levels(self, tank_key: Any, start_date: Optional[str] = None) -> List[TankReading]:
        """GET /consumer/api/tanks/{key}/levels — raw reading history.

        ``start_date`` ("YYYY-MM-DD") mirrors the v5.9.5 app, which calls
        ``/levels?startDate=<date>`` to bound the query; omit it for the
        v5.1.5-style unbounded history. Sorts newest-first, caps at 30 (app rule).
        """
        path = f"/consumer/api/tanks/{tank_key}/levels"
        if start_date:
            path += "?startDate=" + start_date
        data = self._get(path)
        levels = (data or {}).get("levels") or []
        readings = [
            TankReading(
                reading_date=l.get("readingDate", ""),
                percent=l.get("percent"),
                volume=l.get("volume"),
                extra={k: v for k, v in l.items()
                       if k not in ("readingDate", "percent", "volume")},
            )
            for l in levels
        ]
        readings.sort(key=lambda r: r.reading_date, reverse=True)  # app: moment.utc diff
        return readings[:30]

    def get_tank_status(self) -> Dict[str, Any]:
        """High-level query: customer + every tank with current status and history.

        This is the exact request sequence the dashboard performs (module 1264):
        one GET /consumer/api, then one GET .../levels per tank.
        """
        if not self.session:
            raise AuthenticationError("login() or use_token() required first")
        raw = self.get_consumer_data()

        tanks_out: List[TankStatus] = []
        for t in raw.get("tanks") or []:
            key = t.get("key")
            levels = self.get_tank_levels(key) if key is not None else []

            # App post-processing (module 1488):
            name = t.get("name")
            if name is None or str(name).isdigit():
                name = f"Tank #{name if name is not None else '?'}"

            latest = levels[0] if levels else None
            percent: Optional[int] = None
            if latest is not None and latest.percent is not None:
                percent = int(max(min(float(latest.percent), 100.0), 0.0))  # floor+clamp

            tanks_out.append(TankStatus(
                key=str(key) if key is not None else "",
                name=name,
                percent=percent,
                latest=latest,
                levels=levels,
                last_delivery_date=t.get("lastDeliveryDate"),
                next_delivery_date=t.get("nextDeliveryDate"),
            ))

        return {
            "customer": {
                "name": raw.get("customerName"),
                "account": raw.get("accountNum"),
                "address": raw.get("address") or {},
                "phone": raw.get("phoneNumber"),
            },
            "tanks": tanks_out,
        }

    def get_logo(self) -> str:
        """GET /consumer/api/subscribers/{id}/logo — dealer logo URL string."""
        sid = self.session.subscriber_id
        data = self._get(f"/consumer/api/subscribers/{sid}/logo")
        return data if isinstance(data, str) else json.dumps(data)

    def get_dealer_contacts(self) -> Any:
        """GET /consumer/api/subscribers/{id}/tmsContacts?dealerId={id}."""
        sid = self.session.subscriber_id
        did = self.session.dealer_id or ""
        return self._get(f"/consumer/api/subscribers/{sid}/tmsContacts?dealerId={did}")

    # -- account management ----------------------------------------------------

    def username_available(self, username: str) -> bool:
        """GET /consumer/usernameAvailable/{username} (module 1263)."""
        data = self._get(f"/consumer/usernameAvailable/{username}", auth=False)
        return bool((data or {}).get("isAvailable"))

    def register(self, username: str, email: str, password: str, confirm_password: str,
                 account_number: str, phone_number: str, serial_number: str) -> Any:
        """POST /consumer/register (module 1263)."""
        return self._post("/consumer/register", {
            "username": username, "email": email, "password": password,
            "confirmPassword": confirm_password, "accountNumber": account_number,
            "phoneNumber": phone_number, "serialNumber": serial_number,
        }, auth=False)

    def recover_username(self, email: str, serial_number: str) -> Any:
        """POST /consumer/recoverUsername (module 1505)."""
        return self._post("/consumer/recoverUsername",
                         {"email": email, "serialNumber": serial_number}, auth=False)

    def change_password(self, username: str, new_password: str, confirm: str) -> Any:
        """POST /consumer/changePassword — no token needed, uses tenant code (module 1508)."""
        return self._post("/consumer/changePassword", {
            "username": username, "newPassword": new_password,
            "confirmNewPassword": confirm, "code": TENANT_CODE,
        }, auth=False)

    def change_password_consumer(self, old_password: str, new_password: str,
                                 reenter_password: str) -> Any:
        """POST /consumer/changePasswordConsumer — token + tenant code (module 1507)."""
        return self._post("/consumer/changePasswordConsumer", {
            "oldPassword": old_password, "newPassword": new_password,
            "reenterPassword": reenter_password, "code": TENANT_CODE,
        })

    def delete_account(self, username: str) -> Any:
        """POST /consumer/delete (module 1192)."""
        return self._post("/consumer/delete", {"username": username})

    # -- monitor provisioning ----------------------------------------------------

    def validate_monitor(self, serial: str, monitor_type: int) -> Any:
        """POST /tms/validate {serial, monitorType} — app polls this (module 1086).

        Verified live response (v5.9.5 server): {canContinue, canRetry,
        continueMessage, retryMessage, isCheck}; drive the retry loop off
        canContinue/canRetry.
        """
        return self._post("/tms/validate", {"serial": serial, "monitorType": monitor_type},
                          timeout=4.5)

    def map_monitor_to_tank(self, tank_key: Any, serial_number: str,
                            monitor_type: str = "TMS") -> Any:
        """POST /api/subscribers/{sub}/containers/{tankKey}/monitors (module 1183)."""
        sid = self.session.subscriber_id
        path = f"/api/subscribers/{sid}/containers/{tank_key}/monitors"
        return self._post(path, {"serialNumber": serial_number, "type": monitor_type})

    def install_geometry(self, tank_key: Any, shape_id: int, height: float, width: float,
                         length: float, sensor_offset: float, outlet_height: float,
                         safe_capacity: float, monitor_type: int, multiplier: float,
                         container_geometry_key: int,
                         location_id: int = 1, antenna_type_id: int = 1) -> Any:
        """PUT /api/subscribers/{sub}/containers/{tankKey}/monitors (module 1183).

        App rule of thumb: for monitorType not in {1, 6} the app sends
        locationId=2 and monitorAntennaTypeId=2.
        """
        sid = self.session.subscriber_id
        if monitor_type not in (1, 6):
            location_id, antenna_type_id = 2, 2
        path = f"/api/subscribers/{sid}/containers/{tank_key}/monitors"
        return self._put(path, {
            "locationId": location_id, "monitorAntennaTypeId": antenna_type_id,
            "shapeId": shape_id, "height": height, "width": width, "length": length,
            "sensorOffset": sensor_offset, "outletHeight": outlet_height,
            "safeCapacity": safe_capacity, "type": monitor_type,
            "multiplier": multiplier, "containerGeometryKey": int(container_geometry_key),
        })

    # -- notifications & verification codes (v5.9.5 endpoints; see GREMLIN_API.md §8.3) --

    def set_notification_pref(self, expo_token: str, notify: bool,
                              username: Optional[str] = None) -> Any:
        """POST /consumer/api/notification/notify {username, tokens, notify}.

        v5.1.5 used the retired alert service ({alertUrl}notify); v5.9.5 moved it
        onto the main API. Requires login (x-access-token).
        """
        u = username or self.session.username
        return self._post("/consumer/api/notification/notify",
                          {"username": u, "tokens": expo_token, "notify": notify})

    def send_verification_code(self, username: str) -> Any:
        """POST /consumer/recoverUsername/sendcode {username, createdOn}.

        Emails the code used before /consumer/changePassword.
        (v5.1.5 equivalent: {alertUrl}sendcode.)
        """
        import datetime as _dt
        return self._post("/consumer/recoverUsername/sendcode",
                          {"username": username,
                           "createdOn": _dt.datetime.now().isoformat()})

    def check_verification_code(self, email: str, code: str) -> Any:
        """POST /consumer/recoverUsername/checkcode {email, code, createdOn}.

        (v5.1.5 equivalent: {alertUrl}checkcode.)
        """
        import datetime as _dt
        return self._post("/consumer/recoverUsername/checkcode",
                          {"email": email, "code": code,
                           "createdOn": _dt.datetime.now().isoformat()})

    # -- constants catalogs (v5.9.5 hosts; verified live) ----------------------

    def get_constants(self) -> Any:
        """GET https://tank-monitor.brite2.com/constants/ams (verified live).

        v5.1.5 called this on the retired monitor.service.aa-api.com host;
        v5.9.5 moved it to tank-monitor.brite2.com with the same envelope.
        """
        data = self._get(CONSTANTS_URL, auth=False, timeout=30.0)
        row = (data or {}).get("result", [{}])[0]
        return {
            "monitorTypes": json.loads(row.get("MonitorType", "[]")),
            "containerGeometrys": json.loads(row.get("ContainerGeometry", "[]")),
        }

    def get_multipliers(self) -> Any:
        """GET https://tank-monitor.brite2.com/constant/multipliers (verified live)."""
        data = self._get(MULTIPLIERS_URL, auth=False, timeout=30.0)
        return json.loads((data or {}).get("result", [{}])[0].get("ContainerGeometry", "[]"))

    # -- local device provisioning (module 1190) --------------------------------

    def device_get_info(self, base: str = DEVICE_AP) -> Dict[str, Any]:
        """GET the monitor's setup page (http://192.168.4.1) and scrape it.

        Returns {monitor_serial, ssids} like the app does.
        """
        html = self._request("GET", base, auth=False, timeout=30.0)
        if not isinstance(html, str):
            html = str(html)
        serial = ""
        m = re.search(r'<td class="style23" align="left">\s*(\d+)\s*</td>', html)
        if m:
            serial = m.group(1).lstrip("0")
        ssids = [s for s in re.findall(r'<option value="(.*?)">', html)
                 if s not in ("choose_from_list", "manually_entered")]
        return {"monitor_serial": serial, "ssids": ssids}

    def device_set_upload_endpoint(self, url: Optional[str] = None, port: Optional[Any] = None,
                                   base: str = DEVICE_AP) -> Any:
        """POST /data?command=send with a TEKSettings body (SURL/SPORT).

        Defaults come from /tms/config; the v5.9.5 app fallback is
        http://monitors.angusenergy.net port 344 (v5.1.5 used
        http://monitors.paygo.net/).
        """
        ep = self.monitor_endpoint or {}
        surl = url or ep.get("url") or (FALLBACK_INGEST_URL + "/")
        sport = port if port is not None else (ep.get("port") or FALLBACK_INGEST_PORT)
        body = "TEKSettings={'SURL':'%s','SPORT':'%s'}" % (surl, sport)
        return self._request("POST", f"{base}/data?command=send", body=body,
                             auth=False, timeout=5.0)

    def device_set_wifi(self, ssid: str, password: str, base: str = DEVICE_AP) -> Any:
        """POST /config?command=wifi with {ssid, password} (module 1189/1190)."""
        return self._request("POST", f"{base}/config?command=wifi",
                             body={"ssid": ssid, "password": password},
                             auth=False, timeout=5.0)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _fmt_date(d: Optional[str]) -> str:
    """Render YYYY-MM-DD as MM/DD/YYYY like the app; pass through anything else."""
    if not d:
        return "—"
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", d)
    return f"{m.group(2)}/{m.group(3)}/{m.group(1)}" if m else d


def print_report(status: Dict[str, Any], levels: int = 5) -> None:
    """Human-readable tank status report (mirrors the app dashboard)."""
    cust = status["customer"]
    addr = cust.get("address") or {}
    print("=" * 62)
    print(f"Customer : {cust.get('name') or '?'}   (Acct {cust.get('account') or '?'})")
    line1 = addr.get("line1") or ""
    city_st = ", ".join(x for x in (addr.get("city"), addr.get("state")) if x)
    print(f"Address  : {line1}" + (f", {city_st} {addr.get('postalCode') or ''}" if city_st else ""))
    print(f"Phone    : {cust.get('phone') or 'Not Found'}")
    print("=" * 62)

    tanks = status["tanks"]
    if not tanks:
        print("No tanks are associated with this account.")
        return
    print(f"{len(tanks)} tank(s):\n")
    for i, t in enumerate(tanks):
        if t.percent is not None:
            gauge = "#" * (t.percent // 5)
            pct = f"{t.percent}%  [{gauge:<20}]"
            pct_colored = pct if t.percent >= 10 else pct + "  LOW!"
        else:
            pct_colored = "no reading"
        print(f"  [{i}] {t.name}  (key={t.key})")
        print(f"      Fill level  : {pct_colored}")
        if t.latest is not None and t.latest.volume is not None:
            print(f"      Est. volume  : ~{round(t.latest.volume)} gallons "
                  f"(as of {_fmt_date(t.latest.reading_date)})")
        if t.last_delivery_date:
            print(f"      Last delivery : {_fmt_date(t.last_delivery_date)}")
        if t.next_delivery_date:
            print(f"      Next delivery : {_fmt_date(t.next_delivery_date)}")
        if levels > 0 and t.levels:
            print(f"      Recent readings (newest first, {min(levels, len(t.levels))}):")
            for r in t.levels[:levels]:
                vol = f"{round(r.volume):>5} gal" if r.volume is not None else "    —"
                pct_s = f"{r.percent:>5.1f}%" if r.percent is not None else "    —"
                print(f"        {_fmt_date(r.reading_date):>10}   {pct_s}  {vol}")
        print()


def status_to_json(status: Dict[str, Any], levels: int = 5) -> str:
    """JSON representation of the tank status (serialisable)."""

    def tank_json(t: TankStatus) -> Dict[str, Any]:
        return {
            "key": t.key,
            "name": t.name,
            "percent": t.percent,
            "volume_gallons": round(t.latest.volume) if (t.latest and t.latest.volume is not None) else None,
            "reading_date": t.latest.reading_date if t.latest else None,
            "last_delivery_date": t.last_delivery_date,
            "next_delivery_date": t.next_delivery_date,
            "levels": [
                {"readingDate": r.reading_date, "percent": r.percent,
                 "volume": r.volume, **r.extra}
                for r in t.levels[:levels]
            ],
        }

    return json.dumps({
        "customer": status["customer"],
        "tanks": [tank_json(t) for t in status["tanks"]],
    }, indent=2)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Query Angus Energy GREMLIN tank monitor status "
                    "(API reverse-engineered from the Android app).")
    auth = p.add_argument_group("authentication")
    auth.add_argument("-u", "--username", help="GREMLIN app username")
    auth.add_argument("-p", "--password", help="password (prompted if omitted)")
    auth.add_argument("--token", help="reuse an x-access-token instead of logging in")
    auth.add_argument("--subscriber-id", help="subscriberId (required with --token)")
    auth.add_argument("--dealer-id", help="dealerId (optional with --token)")
    out = p.add_argument_group("output")
    out.add_argument("--json", action="store_true", help="emit JSON instead of a report")
    out.add_argument("--levels", type=int, default=5, metavar="N",
                     help="history rows per tank (default 5; 0 disables)")
    out.add_argument("--tank", metavar="KEY",
                     help="restrict output to one tank key")
    out.add_argument("--logo", action="store_true", help="also fetch the dealer logo URL")
    out.add_argument("--contacts", action="store_true", help="also fetch dealer contacts")
    net = p.add_argument_group("network / debugging")
    net.add_argument("--base-url", default=DEFAULT_BASE_URL,
                     help=f"API base (default {DEFAULT_BASE_URL})")
    net.add_argument("--timeout", type=float, default=20.0, help="per-request timeout (s)")
    net.add_argument("--insecure", action="store_true", help="disable TLS verification")
    net.add_argument("-v", "--verbose", action="store_true",
                     help="DEBUG logging: dump every HTTP request/response")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )

    client = GremlinClient(base_url=args.base_url, timeout=args.timeout,
                           verify_tls=not args.insecure)

    try:
        if args.token:
            if not args.subscriber_id:
                print("--subscriber-id is required when using --token", file=sys.stderr)
                return 2
            client.use_token(args.token, args.subscriber_id, args.dealer_id)
        else:
            if not args.username:
                print("Provide --username (or --token + --subscriber-id).", file=sys.stderr)
                return 2
            password = args.password or getpass.getpass(f"Password for {args.username}: ")
            client.login(args.username, password)
            client.get_tms_config()  # informational, like the app

        status = client.get_tank_status()

        if args.tank:
            status["tanks"] = [t for t in status["tanks"] if t.key == args.tank]
            if not status["tanks"]:
                print(f"No tank with key {args.tank!r} (available: "
                      f"{', '.join(t.key for t in client.get_tank_status()['tanks'])})",
                      file=sys.stderr)
                return 2

        if args.logo:
            LOG.info("Dealer logo: %s", client.get_logo())
        if args.contacts:
            LOG.info("Dealer contacts: %s", json.dumps(client.get_dealer_contacts(), indent=2))

        if args.json:
            print(status_to_json(status, args.levels))
        else:
            print_report(status, args.levels)
        return 0

    except AuthenticationError as e:
        LOG.error("Authentication failed: %s", e)
        return 1
    except GremlinAPIError as e:
        LOG.error("API error: %s (status=%s)", e, e.status)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
