# ///////////////////////////////////////////////////////////////
# CREDENTIAL_STORE_FACTORY - Factory for credential store adapters
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Factory creating ``CredentialStorePort`` instances.

Callers go through this factory rather than instantiating ``_KeyringStore``
directly, keeping concrete adapters private to ``adapters/``.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
from typing import Any

# Local imports
from .._types import CredentialStorePort
from ._keyring_store import _KeyringStore

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class CredentialStoreFactory:
    """Factory for creating OS credential store adapters."""

    @staticmethod
    def create_store(
        *,
        backend: Any | None = None,
        use_dpapi: bool = True,
    ) -> CredentialStorePort:
        """Create a ``CredentialStorePort`` backed by the OS keyring.

        Args:
            backend: Optional explicit keyring backend (testing seam).
            use_dpapi: Layer Windows DPAPI over Windows Credential Manager
                on Windows (default: True).

        Returns:
            CredentialStorePort: Configured credential store instance.
        """
        return _KeyringStore(backend=backend, use_dpapi=use_dpapi)
