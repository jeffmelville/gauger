"""GremlinClient — the facade composing the endpoint-group mixins.

    from gremlin import GremlinClient

    client = GremlinClient()
    client.login("user", "pass")          # or client.use_token(...)
    report = client.get_tank_status()     # customer + tanks + levels
    for tank in report.tanks:
        print(tank.display_name, tank.percent, tank.volume_gallons)

Every method maps 1:1 onto an endpoint documented in GREMLIN_API.md.
"""

from __future__ import annotations

import logging
from typing import Any, Optional, Tuple

from ..auth import GremlinAuth, TokenStore
from ..config import DEFAULT_TIMEOUT, Hosts
from ..exceptions import AuthenticationError
from ..models import SignInResponse, TmsConfigResponse
from ..transport import api_json, build_clients
from .account import AccountAPI
from .catalogs import CatalogAPI
from .device import DeviceAPI
from .provisioning import ProvisioningAPI
from .tanks import TankAPI

__all__ = ["GremlinClient"]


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
        self._auth = GremlinAuth(
            self.token_store,
            relogin=self._relogin,
            can_relogin=lambda: self._credentials is not None,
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

    def close(self) -> None:
        self._consumer.close()
        self._catalogs.close()

    def __enter__(self) -> "GremlinClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- plumbing shared by the endpoint mixins --------------------------------

    def _consumer_json(
        self,
        method: str,
        path: str,
        *,
        json_body: Optional[object] = None,
        params: Optional[dict] = None,
        timeout: Optional[float] = None,
    ) -> Any:
        response = self._consumer.request(
            method, path, json=json_body, params=params, timeout=timeout
        )
        return api_json(response)

    def _catalogs_json(self, method: str, path: str, *, timeout: Optional[float] = None) -> Any:
        response = self._catalogs.request(method, path, timeout=timeout)
        return api_json(response)

    # -- session management ------------------------------------------------------

    def _apply_session(self, resp: SignInResponse, username: str) -> None:
        self.username = resp.user.username or username
        self.subscriber_id = resp.user.subscriber_id
        self.dealer_id = resp.user.dealer_id
        self.token_store.set(resp.token, username=self.username)

    def _relogin(self) -> str:
        """One-shot re-login on 401, called from the auth flow.

        Credentials are cleared during the attempt so a failing sign-in
        cannot recurse (the inner 401 propagates as AuthenticationError).
        """
        creds = self._credentials
        if not creds:
            raise AuthenticationError(
                "token was rejected and no credentials are available for re-login"
            )
        self._credentials = None
        try:
            username, password = creds
            resp = self._sign_in_raw(username, password)
            self._apply_session(resp, username)
            return resp.token
        finally:
            self._credentials = creds
