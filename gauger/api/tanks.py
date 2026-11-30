"""Tank status endpoints (GREMLIN_API.md §4) — the core of the API."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, List, Optional, Union

from ..models import ConsumerData, Level, TankStatus, TankStatusReport, TmsConfigResponse
from ..transport import api_json, api_text


class TankAPI:
    """Endpoints on the consumer host; authenticated via x-access-token."""

    async def get_tms_config(self) -> TmsConfigResponse:
        """GET /tms/config → monitor ingest endpoint (SURL/SPORT for devices)."""
        self.tms_config = TmsConfigResponse.model_validate(
            await self._consumer_json("GET", "/tms/config")
        )
        return self.tms_config

    async def get_consumer_data(self) -> ConsumerData:
        """GET /consumer/api — customer record + tank list."""
        return ConsumerData.model_validate(await self._consumer_json("GET", "/consumer/api"))

    async def get_tank_levels(
        self, tank_key: Union[str, int], start_date: Optional[Union[date, str]] = None
    ) -> List[Level]:
        """GET /consumer/api/tanks/{key}/levels — reading history.

        ``start_date`` mirrors the v5.9.5 app's ``?startDate=YYYY-MM-DD``
        window; omit it for the v5.1.5-style unbounded history. Levels are
        sorted newest-first and capped at 30 entries (app module 1488).
        """
        params = None
        if start_date is not None:
            sd = start_date.isoformat() if isinstance(start_date, date) else str(start_date)
            params = {"startDate": sd}
        data = await self._consumer_json(
            "GET", f"/consumer/api/tanks/{tank_key}/levels", params=params
        )
        levels = [Level.model_validate(x) for x in ((data or {}).get("levels") or [])]
        levels.sort(key=lambda lv: lv.reading_date, reverse=True)
        return levels[:30]

    async def get_tank_status(self, days: Optional[int] = None) -> TankStatusReport:
        """High-level query: customer + every tank with current status and history.

        Reproduces the dashboard's request sequence (one /consumer/api, then
        sequential /levels calls per tank) and its post-processing:
        percent = floor(clamp(0,100)), ``"Tank #N"`` name fallback, top-30
        newest-first history. ``days`` bounds each levels query to
        ``startDate = today - N`` (app style).
        """
        data = await self.get_consumer_data()
        start: Optional[date] = None
        if days is not None:
            start = date.today() - timedelta(days=days)

        tanks: List[TankStatus] = []
        for tank in data.tanks:
            levels = (
                await self.get_tank_levels(tank.key, start_date=start) if tank.key else []
            )
            latest = levels[0] if levels else None
            percent: Optional[int] = None
            if latest is not None and latest.percent is not None:
                percent = int(max(min(float(latest.percent), 100.0), 0.0))
            tanks.append(
                TankStatus(
                    key=tank.key,
                    name=tank.name,
                    percent=percent,
                    latest=latest,
                    levels=levels,
                    last_delivery=tank.last_delivery,
                    next_delivery=tank.next_delivery,
                )
            )
        return TankStatusReport(customer=data, tanks=tanks)

    async def get_logo(self) -> str:
        """GET /consumer/api/subscribers/{id}/logo → dealer logo URL string."""
        response = await self._consumer.get(
            f"/consumer/api/subscribers/{self.subscriber_id}/logo"
        )
        return api_text(response)

    async def get_dealer_contacts(self) -> Any:
        """GET /consumer/api/subscribers/{id}/tmsContacts?dealerId={id}."""
        params = {"dealerId": self.dealer_id} if self.dealer_id else None
        response = await self._consumer.get(
            f"/consumer/api/subscribers/{self.subscriber_id}/tmsContacts", params=params
        )
        return api_json(response)

    async def set_notification_pref(
        self, expo_token: str, notify: bool, username: Optional[str] = None
    ) -> Any:
        """POST /consumer/api/notification/notify — push prefs (v5.9.5)."""
        body = {"username": username or self.username, "tokens": expo_token, "notify": notify}
        return await self._consumer_json(
            "POST", "/consumer/api/notification/notify", json_body=body
        )
