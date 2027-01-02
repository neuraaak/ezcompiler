# ///////////////////////////////////////////////////////////////
# KEYRING_STORE - Trusted OS credential store adapter via keyring
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Secure OS credential store backed by Python ``keyring``.

Only explicitly trusted OS vault backends are permitted:
- Windows Credential Manager (``WinVaultKeyring``) + optional DPAPI envelope
- macOS Keychain (``macOS.Keychain``)
- Linux Freedesktop Secret Service (``SecretService.Keyring``)
- Linux KDE KWallet (``kwallet.DBusKeyring``)

Plaintext, null, fail, and unverified third-party backends are refused so
ezcompiler never silently persists secrets in plaintext files.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import contextlib
import sys
from typing import Any

# Third-party imports
import keyring
from keyring.errors import (
    InitError,
    KeyringError,
    KeyringLocked,
    NoKeyringError,
    PasswordDeleteError,
)

# Local imports
from ..shared import BackendHealth
from ..shared.exceptions import (
    AuthError,
    CredentialProtectionError,
    KeyringLockedError,
    KeyringUnavailableError,
)
from ._windows_dpapi import WindowsDpapiEnvelope

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

TRUSTED_BACKENDS: frozenset[str] = frozenset(
    {
        "keyring.backends.Windows.WinVaultKeyring",
        "keyring.backends.macOS.Keychain",
        "keyring.backends.SecretService.Keyring",
        "keyring.backends.kwallet.DBusKeyring",
    }
)
"""Allowlist of OS credential vault backends trusted for secret persistence."""

UNTRUSTED_BACKEND_PREFIXES: tuple[str, ...] = (
    "keyring.backends.fail.",
    "keyring.backends.null.",
    "keyrings.alt.",
)
"""Backend module prefixes that must always be rejected."""

WINDOWS_VAULT_BACKEND = "keyring.backends.Windows.WinVaultKeyring"
"""Fully-qualified class name of the Windows Credential Manager backend."""

WINDOWS_MAX_CREDENTIAL_BYTES = 2560
"""Win32 CRED_MAX_CREDENTIAL_BLOB_SIZE (bytes in UTF-16LE)."""

# ///////////////////////////////////////////////////////////////
# HELPERS
# ///////////////////////////////////////////////////////////////


def _backend_fqn(backend: Any) -> str:
    """Return the fully-qualified class name of ``backend``."""
    cls = type(backend)
    return f"{cls.__module__}.{cls.__qualname__}"


def _unwrap_backend(backend: Any) -> Any:
    """Resolve the active leaf backend when ``ChainerBackend`` wraps several."""
    if _backend_fqn(backend) != "keyring.backends.chainer.ChainerBackend":
        return backend
    sub_backends = getattr(backend, "backends", None)
    if not sub_backends:
        return backend
    viable: list[tuple[float, Any]] = []
    for candidate in sub_backends:
        with contextlib.suppress(TypeError, ValueError, AttributeError, RuntimeError):
            prio = float(candidate.priority)
            if prio > 0:
                viable.append((prio, candidate))
    if not viable:
        return backend
    viable.sort(key=lambda item: item[0], reverse=True)
    return _unwrap_backend(viable[0][1])


def _is_trusted_name(name: str) -> bool:
    """Return True only when ``name`` is explicitly allowlisted."""
    if name.startswith(UNTRUSTED_BACKEND_PREFIXES):
        return False
    return name in TRUSTED_BACKENDS


def _untrusted_reason(name: str) -> str:
    """Build an actionable diagnostic for an untrusted or missing backend."""
    if name.startswith("keyring.backends.fail."):
        return (
            f"No OS credential store backend is available ({name}). "
            "Use environment variables (e.g. in CI/headless sessions) or "
            "configure an OS keyring service (Windows Credential Manager, "
            "macOS Keychain, or Freedesktop Secret Service / KWallet)."
        )
    if name.startswith(("keyring.backends.null.", "keyrings.alt.")):
        return (
            f"Refusing insecure or non-persistent keyring backend '{name}'. "
            "ezcompiler never stores secrets in plaintext files or null stores. "
            "Use an OS credential vault or export environment variables."
        )
    return (
        f"Untrusted keyring backend '{name}'. "
        "Only native OS vaults (Windows Credential Manager, macOS Keychain, "
        "Secret Service, KWallet) are accepted."
    )


# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class _KeyringStore:
    """Trusted OS credential store implementing ``CredentialStorePort``.

    Args:
        backend: Optional explicit keyring backend (primarily for testing).
            When omitted, ``keyring.get_keyring()`` is queried lazily.
        use_dpapi: Wrap secrets with Windows DPAPI on Windows (default: True).
        dpapi_envelope: Optional ``WindowsDpapiEnvelope`` instance (testing seam).
        platform_name: Override for ``sys.platform`` (testing seam).
    """

    def __init__(
        self,
        *,
        backend: Any | None = None,
        use_dpapi: bool = True,
        dpapi_envelope: WindowsDpapiEnvelope | None = None,
        platform_name: str | None = None,
    ) -> None:
        self._explicit_backend = backend
        self._use_dpapi = use_dpapi
        self._platform = platform_name if platform_name is not None else sys.platform
        self._dpapi = dpapi_envelope or WindowsDpapiEnvelope(
            platform_name=self._platform
        )

    def _get_backend(self) -> Any:
        """Return the resolved active keyring backend."""
        raw = (
            self._explicit_backend
            if self._explicit_backend is not None
            else keyring.get_keyring()
        )
        return _unwrap_backend(raw)

    def _dpapi_active(self, backend_name: str) -> bool:
        """Return True when the Windows DPAPI envelope applies."""
        return (
            self._use_dpapi
            and self._dpapi.is_supported
            and backend_name == WINDOWS_VAULT_BACKEND
        )

    def check_backend(self) -> BackendHealth:
        """Inspect the active keyring backend without raising on untrusted ones."""
        try:
            backend = self._get_backend()
        except KeyringLocked as exc:
            return BackendHealth(
                backend_name="locked",
                trusted=False,
                available=False,
                reason=f"OS credential store is locked: {exc}",
            )
        except (NoKeyringError, InitError, KeyringError) as exc:
            return BackendHealth(
                backend_name="unavailable",
                trusted=False,
                available=False,
                reason=f"OS credential store could not be initialized: {exc}",
            )

        name = _backend_fqn(backend)
        if not _is_trusted_name(name):
            return BackendHealth(
                backend_name=name,
                trusted=False,
                available=False,
                reason=_untrusted_reason(name),
            )
        return BackendHealth(
            backend_name=name,
            trusted=True,
            available=True,
            dpapi_enabled=self._dpapi_active(name),
        )

    def _require_trusted_backend(self) -> tuple[Any, str]:
        """Return ``(backend, fqn)`` or raise when unavailable/untrusted."""
        try:
            backend = self._get_backend()
        except KeyringLocked as exc:
            raise KeyringLockedError(
                "OS credential store is locked. Unlock your keyring session "
                "or provide credentials via environment variables."
            ) from exc
        except (NoKeyringError, InitError, KeyringError) as exc:
            raise KeyringUnavailableError(
                f"OS credential store is unavailable: {exc}"
            ) from exc

        name = _backend_fqn(backend)
        if not _is_trusted_name(name):
            raise KeyringUnavailableError(_untrusted_reason(name))
        return backend, name

    def get_secret(self, service: str, account: str) -> str | None:
        """Read a secret for ``(service, account)`` from the OS vault."""
        backend, name = self._require_trusted_backend()
        try:
            stored = backend.get_password(service, account)
        except KeyringLocked as exc:
            raise KeyringLockedError(
                "OS credential store is locked while reading credentials. "
                "Unlock your keyring or use environment variables."
            ) from exc
        except (NoKeyringError, InitError) as exc:
            raise KeyringUnavailableError(
                f"OS credential store became unavailable: {exc}"
            ) from exc
        except KeyringError as exc:
            raise AuthError(
                f"Failed to read credentials from OS store ({name})."
            ) from exc

        if stored is None:
            return None
        if self._dpapi_active(name):
            return self._dpapi.unprotect(stored)
        return str(stored)

    def set_secret(self, service: str, account: str, secret: str) -> None:
        """Persist ``secret`` for ``(service, account)`` in the OS vault."""
        if not secret:
            raise AuthError("Cannot store an empty credential secret.")
        backend, name = self._require_trusted_backend()
        payload = self._dpapi.protect(secret) if self._dpapi_active(name) else secret
        self._check_size_limit(name, payload)
        try:
            backend.set_password(service, account, payload)
        except KeyringLocked as exc:
            raise KeyringLockedError(
                "OS credential store is locked while saving credentials. "
                "Unlock your keyring session and try again."
            ) from exc
        except (NoKeyringError, InitError) as exc:
            raise KeyringUnavailableError(
                f"OS credential store is unavailable: {exc}"
            ) from exc
        except KeyringError as exc:
            raise AuthError(
                f"Failed to persist credentials in OS store ({name})."
            ) from exc

    def delete_secret(self, service: str, account: str) -> bool:
        """Delete ``(service, account)`` from the OS vault.

        Returns True when an entry was deleted, False when it was already absent.
        """
        backend, name = self._require_trusted_backend()
        try:
            backend.delete_password(service, account)
        except PasswordDeleteError:
            return False
        except KeyringLocked as exc:
            raise KeyringLockedError(
                "OS credential store is locked while deleting credentials."
            ) from exc
        except (NoKeyringError, InitError) as exc:
            raise KeyringUnavailableError(
                f"OS credential store is unavailable: {exc}"
            ) from exc
        except KeyringError as exc:
            raise AuthError(
                f"Failed to delete credentials from OS store ({name})."
            ) from exc
        return True

    def get_store_name(self) -> str:
        """Return a human-readable description of the active store."""
        health = self.check_backend()
        if health.dpapi_enabled:
            return f"{health.backend_name} (DPAPI)"
        return health.backend_name

    @staticmethod
    def _check_size_limit(backend_name: str, payload: str) -> None:
        """Enforce Windows Credential Manager's 2560-byte blob limit."""
        if backend_name != WINDOWS_VAULT_BACKEND:
            return
        size_bytes = len(payload.encode("utf-16-le"))
        if size_bytes > WINDOWS_MAX_CREDENTIAL_BYTES:
            raise CredentialProtectionError(
                f"Credential payload ({size_bytes} bytes UTF-16LE) exceeds "
                f"Windows Credential Manager limit ({WINDOWS_MAX_CREDENTIAL_BYTES} bytes)."
            )
