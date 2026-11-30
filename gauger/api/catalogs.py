"""Constants catalogs on the tank-monitor host (v5.9.5; verified live)."""

from __future__ import annotations

from typing import List

from ..models import (
    ConstantsResponse,
    ContainerGeometry,
    MonitorType,
    MultiplierEntry,
    MultipliersResponse,
)


class CatalogAPI:
    """Public endpoints on the catalogs host — no auth required."""

    async def get_constants(self) -> ConstantsResponse:
        """GET constants/ams → monitor types + container geometry presets.

        The v5.9.5 app joins the *relative* path 'constants/ams' onto the
        trailing-slash base https://tank-monitor.brite2.com/ — preserved here.
        Both response columns are JSON-encoded strings (see models.ConstantsRow).
        """
        return ConstantsResponse.model_validate(
            await self._catalogs_json("GET", "constants/ams")
        )

    async def get_monitor_types(self) -> List[MonitorType]:
        return (await self.get_constants()).monitor_types

    async def get_container_geometries(self) -> List[ContainerGeometry]:
        return (await self.get_constants()).container_geometries

    async def get_multipliers(self) -> List[MultiplierEntry]:
        """GET constant/multipliers — geometry dimensions keyed by multiplier."""
        data = await self._catalogs_json("GET", "constant/multipliers")
        return MultipliersResponse.model_validate(data).multipliers
