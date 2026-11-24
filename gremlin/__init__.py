"""gremlin — client library and CLI for the GREMLIN tank monitoring API."""

from .api import GremlinClient
from .auth import TokenStore
from .config import Hosts
from .exceptions import AuthenticationError, GremlinAPIError

__version__ = "2.0.0"
__all__ = [
    "GremlinClient",
    "TokenStore",
    "Hosts",
    "GremlinAPIError",
    "AuthenticationError",
    "__version__",
]
