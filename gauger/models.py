"""Pydantic v2 models for the GREMLIN consumer API wire format.

These models are executable documentation: every field name, alias, and
quirk (dates as ``YYYY-MM-DD``, JSON-encoded strings inside JSON, epoch-ms
timestamps) matches what the app consumes and what GREMLIN_API.md records.
Unknown fields are preserved (``extra="allow"``) so the models tolerate
server-side additions without breaking.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from typing import Annotated, Any, List, Optional, Union

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

_DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def _coerce_date(value: Any) -> Any:
    """Accept 'YYYY-MM-DD' and anything with that prefix (e.g. full timestamps)."""
    if isinstance(value, str):
        m = _DATE_PREFIX.match(value.strip())
        if m:
            return m.group(1)
    return value


def _ms_epoch(value: Any) -> Any:
    """Convert epoch-milliseconds (the app's ``createdOn``) to a UTC datetime."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value / 1000.0, tz=timezone.utc)
    return value


def _decode_json_string(value: Any) -> Any:
    """Decode the API's JSON-in-JSON columns (result[0].MonitorType etc.)."""
    if isinstance(value, str):
        return json.loads(value)
    return value


WireDate = Annotated[date, BeforeValidator(_coerce_date)]
WireMsEpoch = Annotated[datetime, BeforeValidator(_ms_epoch)]


def _to_str(value: Any) -> Any:
    """Coerce wire numbers to strings.

    The live API sends tank keys (and numeric tank names) as JSON numbers;
    the app never notices because JS interpolates them into URLs. Keys are
    opaque tokens to us, so accept both wire forms.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else str(value)
    return value


WireString = Annotated[str, BeforeValidator(_to_str)]


def _json_string(value: Any) -> Any:
    """Decode the API's JSON-in-JSON columns (result[0].MonitorType etc.)."""
    return json.loads(value) if isinstance(value, str) else value


def JsonEncoded(item_type: Any) -> Any:
    """Annotation for columns the server sends as JSON-encoded strings."""
    return Annotated[List[item_type], BeforeValidator(_json_string)]


class Wire(BaseModel):
    """Base model: tolerate unknown fields, allow construction by python names."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)


# ---------------------------------------------------------------------------
# Session / config
# ---------------------------------------------------------------------------


class User(Wire):
    subscriber_id: Optional[Union[int, str]] = Field(default=None, alias="subscriberId")
    dealer_id: Optional[Union[int, str]] = Field(default=None, alias="dealerId")
    username: Optional[str] = None
    email: Optional[str] = None


class SignInResponse(Wire):
    token: str
    user: User = Field(default_factory=User)


class IngestEndpoint(Wire):
    """``/tms/config`` → monitorAPI: the device-side upload destination."""

    url: Optional[str] = None
    port: Optional[int] = None


class TmsConfigResponse(Wire):
    monitor_api: IngestEndpoint = Field(default_factory=IngestEndpoint, alias="monitorAPI")


# ---------------------------------------------------------------------------
# Tank status
# ---------------------------------------------------------------------------


class Address(Wire):
    line1: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    postal_code: Optional[str] = Field(default=None, alias="postalCode")


class Level(Wire):
    """One tank reading; the newest entry is the current status."""

    reading_date: WireDate = Field(alias="readingDate")
    percent: Optional[float] = None
    volume: Optional[float] = None


class Tank(Wire):
    key: WireString                        # the wire sends a JSON number (e.g. 16618)
    name: Optional[WireString] = None       # numeric names arrive as numbers too
    last_delivery: Optional[WireDate] = Field(default=None, alias="lastDeliveryDate")
    next_delivery: Optional[WireDate] = Field(default=None, alias="nextDeliveryDate")

    @property
    def display_name(self) -> str:
        """App rule (module 1488): numeric names render as 'Tank #<name>'."""
        if self.name is None or self.name.isdigit():
            return f"Tank #{self.name if self.name is not None else '?'}"
        return self.name


class ConsumerData(Wire):
    """``GET /consumer/api`` — customer record + tank list."""

    customer_name: Optional[str] = Field(default=None, alias="customerName")
    account_num: Optional[WireString] = Field(default=None, alias="accountNum")
    address: Optional[Address] = None
    phone_number: Optional[str] = Field(default=None, alias="phoneNumber")
    tanks: List[Tank] = Field(default_factory=list)


class TankStatus(Wire):
    """Computed tank snapshot (the dashboard data model, app module 1488/1264)."""

    key: WireString
    name: Optional[WireString] = None
    percent: Optional[int] = None          # floor(clamp(percent, 0, 100)); None = no reading
    latest: Optional[Level] = None         # newest reading == current status
    levels: List[Level] = Field(default_factory=list)
    last_delivery: Optional[WireDate] = Field(default=None, alias="lastDeliveryDate")
    next_delivery: Optional[WireDate] = Field(default=None, alias="nextDeliveryDate")

    @property
    def display_name(self) -> str:
        if self.name is None or self.name.isdigit():
            return f"Tank #{self.name if self.name is not None else '?'}"
        return self.name

    @property
    def volume_gallons(self) -> Optional[float]:
        return self.latest.volume if self.latest is not None else None

    @property
    def next_delivery_active(self) -> bool:
        """App rule (module 1488): show nextDeliveryDate only if date+1 > today."""
        if self.next_delivery is None:
            return False
        from datetime import timedelta

        return (self.next_delivery + timedelta(days=1)) > date.today()


class TankStatusReport(Wire):
    customer: ConsumerData
    tanks: List[TankStatus] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Catalogs (constants / multipliers) — JSON-encoded strings inside JSON
# ---------------------------------------------------------------------------


class MonitorType(Wire):
    monitor_type_key: int = Field(alias="MonitorTypeKey")
    monitor_type_name: Optional[str] = Field(default=None, alias="MonitorTypeName")
    monitor_type_description: Optional[str] = Field(default=None, alias="MonitorTypeDescription")
    monitor_type_image_url: Optional[str] = Field(default=None, alias="MonitorTypeImageURL")


class ContainerGeometry(Wire):
    container_geometry_key: Optional[int] = Field(default=None, alias="ContainerGeometryKey")
    container_geometry_sequence: Optional[int] = Field(default=None, alias="ContainerGeometrySequence")
    container_content_type_key: Optional[int] = Field(default=None, alias="ContainerContentTypeKey")
    container_shape_key: Optional[int] = Field(default=None, alias="ContainerShapeKey")
    container_shape_name: Optional[str] = Field(default=None, alias="ContainerShapeName")
    title: Optional[str] = Field(default=None, alias="Title")
    container_image_url: Optional[str] = Field(default=None, alias="ContainerImageURL")
    preset: Optional[bool] = Field(default=None, alias="Preset")
    multiplier: Optional[float] = Field(default=None, alias="Multiplier")
    height: Optional[float] = Field(default=None, alias="Height")
    width: Optional[float] = Field(default=None, alias="Width")
    length: Optional[float] = Field(default=None, alias="Length")
    diameter: Optional[float] = Field(default=None, alias="Diameter")
    sensor_offset: Optional[float] = Field(default=None, alias="SensorOffset")
    outlet_height: Optional[float] = Field(default=None, alias="OutletHeight")
    safe_capacity: Optional[float] = Field(default=None, alias="SafeCapacity")


class ConstantsRow(Wire):
    """``result[0]`` of /constants/ams — both columns are JSON-encoded strings."""

    monitor_type: JsonEncoded(MonitorType) = Field(alias="MonitorType")
    container_geometry: JsonEncoded(ContainerGeometry) = Field(alias="ContainerGeometry")


class ConstantsResponse(Wire):
    result: List[ConstantsRow] = Field(default_factory=list)

    @property
    def monitor_types(self) -> List[MonitorType]:
        return self.result[0].monitor_type if self.result else []

    @property
    def container_geometries(self) -> List[ContainerGeometry]:
        return self.result[0].container_geometry if self.result else []


class MultiplierEntry(Wire):
    container_geometry_multiplier_key: Optional[int] = Field(
        default=None, alias="ContainerGeometryMultiplierKey")
    container_geometry_key: Optional[int] = Field(default=None, alias="ContainerGeometryKey")
    container_geometry_multiplier: Optional[float] = Field(
        default=None, alias="ContainerGeometryMultiplier")
    height: Optional[float] = Field(default=None, alias="Height")
    width: Optional[float] = Field(default=None, alias="Width")
    length: Optional[float] = Field(default=None, alias="Length")


class MultipliersRow(Wire):
    container_geometry: JsonEncoded(MultiplierEntry) = Field(alias="ContainerGeometry")


class MultipliersResponse(Wire):
    result: List[MultipliersRow] = Field(default_factory=list)

    @property
    def multipliers(self) -> List[MultiplierEntry]:
        return self.result[0].container_geometry if self.result else []


# ---------------------------------------------------------------------------
# Account management results
# ---------------------------------------------------------------------------


class UsernameAvailableResult(Wire):
    is_available: bool = Field(default=False, alias="isAvailable")


class RegisterResult(Wire):
    is_locked: bool = Field(default=False, alias="isLocked")
    msg: Optional[str] = None


class RecoveredUsername(Wire):
    username: Optional[str] = None
    created_on: Optional[WireMsEpoch] = Field(default=None, alias="createdOn")


class RecoverUsernameResult(Wire):
    success: bool = False
    msg: Union[str, List[RecoveredUsername], None] = None


class ChangePasswordResult(Wire):
    """Success when ``error`` is null/absent (app module 1508)."""

    error: Optional[str] = None


class DeleteResultInner(Wire):
    deleted: bool = False
    error: Optional[str] = None


class DeleteResult(Wire):
    result: DeleteResultInner = Field(default_factory=DeleteResultInner)


class ValidateResult(Wire):
    """``POST /tms/validate`` (verified live: server drives the retry loop)."""

    can_continue: bool = Field(default=False, alias="canContinue")
    can_retry: bool = Field(default=False, alias="canRetry")
    continue_message: Optional[str] = Field(default=None, alias="continueMessage")
    retry_message: Optional[str] = Field(default=None, alias="retryMessage")
    is_check: Optional[str] = Field(default=None, alias="isCheck")


class DeviceInfo(Wire):
    """Scraped from the monitor's setup AP at http://192.168.4.1."""

    monitor_serial: str = ""
    ssids: List[str] = Field(default_factory=list)
