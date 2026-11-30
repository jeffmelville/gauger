"""GremlinClient — the async facade composing the endpoint-group mixins.

    from gauger import GremlinClient

    async with GremlinClient() as client:
        await client.login("user", "pass")          # or client.use_token(...)
        report = await client.get_tank_status()     # customer + tanks + levels
        for tank in report.tanks:
            print(tank.display_name, tank.percent, tank.volume_gallons)

Every method maps 1:1 onto an endpoint documented in GREMLIN_API.md.
"""

from __future__ import annotations

import asyncio
import logging
from contextvars import ContextVar
from typing import Any, Optional, Tuple

from ..auth import GremlinAuth, TokenStore
from ..config import DEFAULT_TIMEOUT, Hosts
from ..models import SignInResponse, TmsConfigResponse
from ..transport import api_json, build_clients
from .account import AccountAPI
from .catalogs import CatalogAPI
from .device import DeviceAPI
from .provisioning import ProvisioningAPI
from .tanks import TankAPI

__all__ = ["GremlinClient"]

# Task-local guard: an inner sign-in request must not recursively re-login.
_RELOGIN_ACTIVE: ContextVar[bool] = ContextVar("gauger_relogin_active", default=False)


class GremlinClient(AccountAPI, TankAPI, ProvisioningAPI, CatalogAPI, DeviceAPI):
    def __init__(
        self,
        hosts: Optional[Hosts] = None,
        timeout: float = DEFAULT_TIMEOUT,
        verify: bool = True,
        use_keyring: bool = True,
        log: Optional[logging.Logger] = None,
    ):
        self.hosts = hosts or Hosts.current()
        self.token_store = TokenStore(use_keyring=use_keyring)
        self._relogin_lock = asyncio.Lock()
        self._session_version = 0
        self._auth = GremlinAuth(
            self.token_store,
            relogin=self._relogin,
            can_relogin=lambda: (
                self._credentials is not None and not _RELOGIN_ACTIVE.get()
            ),
            session_version=lambda: self._session_version,
        )
        self._consumer, self._catalogs = build_clients(
            self.hosts, auth=self._auth, timeout=timeout, verify=verify
        )
        # Session state (mirrors the app's Config.token — module 1118)
        self.username: Optional[str] = None
        self.subscriber_id: Optional[object] = None
        self.dealer_id: Optional[object] = None
        self.tms_config: Optional[TmsConfigResponse] = None
        self._credentials: Optional[Tuple[str, str]] = None  # in-memory; enables 401 re-login

    async def close(self) -> None:
        """Close both HTTP clients, attempting the second even if the first fails."""
        first_error: Optional[Exception] = None
        try:
            await self._consumer.aclose()
        except Exception as exc:  # pragma: no cover - transport-specific cleanup failure
            first_error = exc
        try:
            await self._catalogs.aclose()
        except Exception as exc:  # pragma: no cover - transport-specific cleanup failure
            if first_error is None:
                first_error = exc
        if first_error is not None:
            raise first_error

    async def __aenter__(self) -> "GremlinClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    # -- plumbing shared by the endpoint mixins --------------------------------

    async def _consumer_json(
        self,
        method: str,
        path: str,
        *,
        json_body: Optional[object] = None,
        params: Optional[dict] = None,
        timeout: Optional[float] = None,
    ) -> Any:
        response = await self._consumer.request(
            method, path, json=json_body, params=params, timeout=timeout
        )
        return api_json(response)

    async def _catalogs_json(
        self, method: str, path: str, *, timeout: Optional[float] = None
    ) -> Any:
        response = await self._catalogs.request(method, path, timeout=timeout)
        return api_json(response)

    # -- session management ------------------------------------------------------

    async def _apply_session(self, resp: SignInResponse, username: str) -> None:
        self.username = resp.user.username or username
        self.subscriber_id = resp.user.subscriber_id
        self.dealer_id = resp.user.dealer_id
        self._session_version += 1
        await self.token_store.aset(resp.token, username=self.username)

    async def _relogin(
        self, rejected_token: Optional[str], request_version: int
    ) -> Optional[str]:
        """Single-flight re-login on 401, called from the auth flow.

        After taking the lock, reuse the session another task already
        refreshed; otherwise sign in once. A task-local guard prevents the
        nested sign-in request from attempting a second re-login.
        """
        async with self._relogin_lock:
            current = await self.token_store.aget()
            if self._session_version != request_version and current:
                return current
            if current and current != rejected_token:
                return current

            creds = self._credentials
            if not creds:
                return None

            marker = _RELOGIN_ACTIVE.set(True)
            try:
                username, password = creds
                resp = await self._sign_in_raw(username, password)
                await self._apply_session(resp, username)
                return resp.token
            finally:
                _RELOGIN_ACTIVE.reset(marker)
