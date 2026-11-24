"""Exception taxonomy mirroring the app's axios interceptor ({message, data, status})."""

from __future__ import annotations

from typing import Any, Optional


class GremlinAPIError(Exception):
    """Error returned by the GREMLIN API (or a transport failure)."""

    def __init__(self, message: str, status: Optional[int] = None, data: Any = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.data = data


class AuthenticationError(GremlinAPIError):
    """401 from the API — invalid credentials, or an expired/rejected token."""
