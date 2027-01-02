# ///////////////////////////////////////////////////////////////
# HTTP_CLIENT_FACTORY - Factory for hardened HTTP client instances
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Factory creating host-locked ``_HttpClient`` instances."""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import time
from collections.abc import Callable, Iterable

# Third-party imports
import requests

# Local imports
from ._http_client import DEFAULT_TIMEOUT, _HttpClient

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class HttpClientFactory:
    """Factory for creating hardened HTTP clients scoped to allowed hosts."""

    @staticmethod
    def create_client(
        allowed_hosts: Iterable[str],
        *,
        secrets: Iterable[str] = (),
        allow_http: bool = False,
        timeout: tuple[float, float] = DEFAULT_TIMEOUT,
        max_retries: int = 3,
        session: requests.Session | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> _HttpClient:
        """Build a host-locked HTTP client."""
        return _HttpClient(
            allowed_hosts,
            secrets=secrets,
            allow_http=allow_http,
            timeout=timeout,
            max_retries=max_retries,
            session=session,
            sleep_fn=sleep_fn,
        )
