"""gauger — async client library and CLI for the GREMLIN tank monitoring API.

The name: a *gauger* measures the contents of a tank; this project is a
digital one for Angus Energy GREMLIN tank monitors.
"""

from .api import GremlinClient
from .auth import TokenStore
from .config import Hosts
from .exceptions import AuthenticationError, GremlinAPIError

__version__ = "4.0.0"
__all__ = [
    "GremlinClient",
    "TokenStore",
    "Hosts",
    "GremlinAPIError",
    "AuthenticationError",
    "__version__",
]
