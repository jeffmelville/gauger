"""Async httpx client construction, logging event hooks, and API error mapping.

The API has two bases with different joining conventions (see
``gauger.config.Hosts``); this module builds one ``httpx.AsyncClient`` per
base, mirroring the app's own two axios instances.
"""

from __future__ import annotations

import logging
from typing import Any, Optional, Tuple

import httpx

from .auth import GremlinAuth
from .config import DEFAULT_TIMEOUT, USER_AGENT, Hosts
from .exceptions import AuthenticationError, GremlinAPIError

LOG = logging.getLogger("gauger.transport")

_SENSITIVE = {"x-access-token", "authorization", "cookie"}


def _mask(headers: Any) -> dict:
    return {k: ("***" if k.lower() in _SENSITIVE else v) for k, v in headers.items()}


async def _log_response(response: httpx.Response) -> None:
    """Event hook: DEBUG logging of request metadata, never body contents.

    Bodies can contain passwords, access tokens, and personal tank data, so
    only their sizes are logged. httpx async response hooks run before the
    content is read, so the hook reads it (legitimate and cached — later
    consumers get the same content).
    """
    request = response.request
    LOG.debug("--> %s %s headers=%s", request.method, request.url, _mask(request.headers))
    if request.content:
        LOG.debug("    body : <%d bytes redacted>", len(request.content))
    try:
        await response.aread()
    except Exception:  # streaming edge cases; logging must never break a call
        return
    LOG.debug("<-- HTTP %s (%d bytes)", response.status_code, len(response.content))
    if response.content and LOG.isEnabledFor(logging.DEBUG):
        LOG.debug("    resp : <%d bytes redacted>", len(response.content))


def build_clients(
    hosts: Hosts,
    auth: Optional[GremlinAuth] = None,
    timeout: float = DEFAULT_TIMEOUT,
    verify: bool = True,
) -> Tuple[httpx.AsyncClient, httpx.AsyncClient]:
    """Build (consumer, catalogs) async clients; consumer carries the auth flow."""
    common = dict(
        headers={"Accept": "application/json", "User-Agent": USER_AGENT},
        timeout=httpx.Timeout(timeout, connect=min(5.0, timeout)),
        event_hooks={"response": [_log_response]},
        verify=verify,
        follow_redirects=True,
    )
    consumer = httpx.AsyncClient(base_url=hosts.consumer, auth=auth, **common)
    catalogs = httpx.AsyncClient(base_url=hosts.catalogs, **common)  # public endpoints
    return consumer, catalogs


def _try_json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return response.text


def api_json(response: httpx.Response) -> Any:
    """Map 4xx/5xx onto the typed error taxonomy; parse JSON otherwise.

    The API's error envelope is ``{"msg": "..."}`` (verified live on 401s);
    ``error``/``message`` are accepted as fallbacks.
    """
    if response.status_code >= 400:
        data = _try_json(response)
        msg = None
        if isinstance(data, dict):
            msg = data.get("msg") or data.get("error") or data.get("message")
        msg = msg or f"HTTP {response.status_code} {response.reason_phrase}"
        if response.status_code == 401:
            raise AuthenticationError(msg, response.status_code, data)
        raise GremlinAPIError(msg, response.status_code, data)
    return _try_json(response)


def api_text(response: httpx.Response) -> str:
    """Like api_json but always returns text (logo URLs, device HTML)."""
    if response.status_code >= 400:
        api_json(response)  # raises via the standard mapping
    parsed = _try_json(response)
    return parsed if isinstance(parsed, str) else response.text
