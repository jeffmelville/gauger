"""Monitor provisioning: serial validation and tank-geometry installation."""

from __future__ import annotations

import asyncio
import logging
from typing import Optional, Union

from ..config import MONITOR_TYPE_TMS
from ..models import ValidateResult

LOG = logging.getLogger("gauger.provisioning")


class ProvisioningAPI:
    """Endpoints on the consumer host (GREMLIN_API.md §6)."""

    async def validate_monitor(self, serial: str, monitor_type: int) -> ValidateResult:
        """POST /tms/validate {serial, monitorType} — app uses a 4.5 s timeout."""
        data = await self._consumer_json(
            "POST",
            "/tms/validate",
            json_body={"serial": serial, "monitorType": monitor_type},
            timeout=4.5,
        )
        return ValidateResult.model_validate(data)

    async def wait_for_monitor(
        self,
        serial: str,
        monitor_type: int,
        attempts: int = 10,
        delay: float = 5.0,
    ) -> ValidateResult:
        """Server-driven poll for /tms/validate (app: 5 s × ~10).

        This is *semantic* polling, distinct from transport retries: the
        server itself reports ``canRetry``/``canContinue`` (verified live), so
        a plain loop driven by the response model is the honest encoding.
        The delay is asynchronous and therefore cancellable.
        """
        result = await self.validate_monitor(serial, monitor_type)
        for _ in range(attempts - 1):
            if result.can_continue or not result.can_retry:
                return result
            LOG.debug("validate: %s — retrying in %.0fs",
                      result.retry_message or "not ready", delay)
            await asyncio.sleep(delay)
            result = await self.validate_monitor(serial, monitor_type)
        return result

    async def map_monitor_to_tank(
        self, tank_key: Union[str, int], serial_number: str, monitor_type: str = MONITOR_TYPE_TMS
    ) -> dict:
        """POST /api/subscribers/{sub}/containers/{tankKey}/monitors {serialNumber, type}."""
        path = f"/api/subscribers/{self.subscriber_id}/containers/{tank_key}/monitors"
        return await self._consumer_json(
            "POST", path, json_body={"serialNumber": serial_number, "type": monitor_type}
        )

    async def install_geometry(
        self,
        tank_key: Union[str, int],
        *,
        shape_id: int,
        height: float,
        width: float,
        length: float,
        sensor_offset: float,
        outlet_height: float,
        safe_capacity: float,
        monitor_type: int,
        multiplier: float,
        container_geometry_key: int,
        location_id: int = 1,
        antenna_type_id: int = 1,
    ) -> dict:
        """PUT /api/subscribers/{sub}/containers/{tankKey}/monitors — geometry install.

        App rule (module 1183): for monitorType not in {1, 6}, locationId and
        monitorAntennaTypeId are forced to 2.
        """
        if monitor_type not in (1, 6):
            location_id, antenna_type_id = 2, 2
        body = {
            "locationId": location_id,
            "monitorAntennaTypeId": antenna_type_id,
            "shapeId": shape_id,
            "height": height,
            "width": width,
            "length": length,
            "sensorOffset": sensor_offset,
            "outletHeight": outlet_height,
            "safeCapacity": safe_capacity,
            "type": monitor_type,
            "multiplier": multiplier,
            "containerGeometryKey": int(container_geometry_key),
        }
        path = f"/api/subscribers/{self.subscriber_id}/containers/{tank_key}/monitors"
        return await self._consumer_json("PUT", path, json_body=body)
