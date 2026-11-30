"""Token storage and the async httpx auth flow (automatic re-login on 401)."""

from __future__ import annotations

import asyncio
import os
from typing import Awaitable, Callable, Optional

import httpx


class TokenStore:
    """Token persistence with graceful degradation: keyring → env → memory.

    The token is written to the OS credential store (Windows Credential
    Manager / macOS Keychain / Secret Service) under service
    ``gauger``, keyed by username — mirroring the app's
    AsyncStorage keys. A missing or broken keyring backend falls back to the
    ``GREMLIN_TOKEN`` environment variable, then to in-memory only.

    The synchronous methods remain available for direct use. Async clients
    use the ``aget``/``aset``/``aclear`` counterparts, which move keyring I/O
    off the event loop.
    """

    SERVICE = "gauger"

    def __init__(self, username: Optional[str] = None, use_keyring: bool = True):
        self.username = username
        self._memory: Optional[str] = None
        self._keyring = None
        if use_keyring:
            try:
                import keyring

                self._keyring = keyring
            except Exception:  # pragma: no cover - headless/CI environments
                self._keyring = None

    def get(self, username: Optional[str] = None) -> Optional[str]:
        username = username or self.username
        if self._memory is not None:
            return self._memory
        if username and self._keyring is not None:
            try:
                token = self._keyring.get_password(self.SERVICE, username)
                if token:
                    return token
            except Exception:
                pass
        return os.environ.get("GREMLIN_TOKEN") or None

    def set(self, token: str, username: Optional[str] = None, persist: bool = True) -> None:
        self._memory = token
        username = username or self.username
        if username:
            self.username = username
        if persist and username and self._keyring is not None:
            try:
                self._keyring.set_password(self.SERVICE, username, token)
            except Exception:
                pass

    def clear(self, username: Optional[str] = None) -> None:
        self._memory = None
        username = username or self.username
        if username and self._keyring is not None:
            try:
                self._keyring.delete_password(self.SERVICE, username)
            except Exception:
                pass

    async def aget(self, username: Optional[str] = None) -> Optional[str]:
        """Async :meth:`get`; keyring/env access runs in a worker thread."""
        return await asyncio.to_thread(self.get, username)

    async def aset(
        self, token: str, username: Optional[str] = None, persist: bool = True
    ) -> None:
        """Async :meth:`set`; persistence runs in a worker thread."""
        await asyncio.to_thread(self.set, token, username, persist)

    async def aclear(self, username: Optional[str] = None) -> None:
        """Async :meth:`clear`; persistence runs in a worker thread."""
        await asyncio.to_thread(self.clear, username)


class GremlinAuth(httpx.Auth):
    """Injects ``x-access-token`` on every request; re-logs-in once on 401.

    The re-login callback (wired up by ``GremlinClient``) re-runs
    ``/consumer/signIn`` with the in-memory credentials, stores the fresh
    token, and the original request is replayed exactly once. When re-login
    isn't possible (no credentials), the 401 passes through unchanged so the
    caller sees the server's own error message.
    """

    def __init__(
        self,
        store: TokenStore,
        relogin: Optional[
            Callable[[Optional[str], int], Awaitable[Optional[str]]]
        ] = None,
        can_relogin: Optional[Callable[[], bool]] = None,
        session_version: Optional[Callable[[], int]] = None,
    ):
        self._store = store
        self._relogin = relogin
        self._can_relogin = can_relogin or (lambda: relogin is not None)
        self._session_version = session_version or (lambda: 0)

    async def async_auth_flow(self, request: httpx.Request):
        token = await self._store.aget()
        version = self._session_version()
        if token:
            request.headers["x-access-token"] = token
        response = yield request
        if (
            response.status_code == 401
            and self._relogin is not None
            and self._can_relogin()
        ):
            fresh = await self._relogin(token, version)
            if fresh:
                request.headers["x-access-token"] = fresh
                yield request  # replay; this response becomes the caller's result
