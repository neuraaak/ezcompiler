# ///////////////////////////////////////////////////////////////
# AUTH_CLIENT_FACTORY - Factory for provider auth client instances
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Factory creating ``_AuthClient`` instances."""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import time
from collections.abc import Callable
from typing import Any

# Third-party imports
import requests

# Local imports
from ._auth_client import _AuthClient, resolve_oauth_client_id, revocation_url

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class AuthClientFactory:
    """Factory for provider authentication validation and OAuth flow clients."""

    @staticmethod
    def create_client(
        *,
        session: requests.Session | None = None,
        boto3_client_factory: Callable[..., Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ) -> _AuthClient:
        """Create an ``_AuthClient`` with optional test doubles."""
        return _AuthClient(
            session=session,
            boto3_client_factory=boto3_client_factory,
            sleep_fn=sleep_fn,
            monotonic_fn=monotonic_fn,
        )

    @staticmethod
    def resolve_oauth_client_id(
        provider: Any,
        explicit: str | None = None,
        *,
        env: Any | None = None,
    ) -> str:
        """Resolve the public OAuth ``client_id`` for Device Flow."""
        return resolve_oauth_client_id(provider, explicit, env=env)

    @staticmethod
    def revocation_url(provider: str, host: str) -> str:
        """Return the provider web URL for manual remote token revocation."""
        return revocation_url(provider, host)
