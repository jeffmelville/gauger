"""Token storage and the httpx auth flow (automatic re-login on 401)."""

from __future__ import annotations

import os
from typing import Callable, Optional

import httpx


class TokenStore:
    """Token persistence with graceful degradation: keyring → env → memory.

    The token is written to the OS credential store (Windows Credential
    Manager / macOS Keychain / Secret Service) under service
    ``gremlin-tank-client``, keyed by username — mirroring the app's
    AsyncStorage keys. A missing or broken keyring backend falls back to the
    ``GREMLIN_TOKEN`` environment variable, then to in-memory only.
    """

    SERVICE = "gremlin-tank-client"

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
        relogin: Optional[Callable[[], str]] = None,
        can_relogin: Optional[Callable[[], bool]] = None,
    ):
        self._store = store
        self._relogin = relogin
        self._can_relogin = can_relogin or (lambda: relogin is not None)

    def auth_flow(self, request: httpx.Request):
        token = self._store.get()
        if token:
            request.headers["x-access-token"] = token
        response = yield request
        if (
            response.status_code == 401
            and self._relogin is not None
            and self._can_relogin()
        ):
            fresh = self._relogin()  # raises AuthenticationError on failure
            request.headers["x-access-token"] = fresh
            yield request  # replay; this response becomes the caller's result
