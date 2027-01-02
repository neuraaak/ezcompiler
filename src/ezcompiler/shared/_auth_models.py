# ///////////////////////////////////////////////////////////////
# AUTH_MODELS - Authentication value objects and redaction models
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Domain models for authentication, credential scopes, and backend health.

Sensitive values (tokens, access keys, refresh tokens) are always redacted
from ``__repr__`` and ``__str__`` so they never leak into logs or tracebacks.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from .._types import AuthProvider, CredentialSource

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

DEFAULT_ACCOUNT = "default"
"""Default profile name when no explicit ``--account`` is specified."""

AUTH_PROVIDERS: tuple[str, ...] = (
    "github",
    "gitlab",
    "bitbucket",
    "r2",
    "server",
)
"""Canonical list of supported authentication providers."""

DEFAULT_AUTH_HOSTS: dict[str, str] = {
    "github": "github.com",
    "gitlab": "gitlab.com",
    "bitbucket": "bitbucket.org",
    "r2": "r2.cloudflarestorage.com",
    "server": "default",
}
"""Default canonical host name per authentication provider."""

type AuthMethod = Literal[
    "token",
    "basic",
    "bearer",
    "job_token",
    "oauth_device",
    "s3_sigv4",
]
"""Authentication scheme used by a resolved credential."""

_REDACTED = "***"

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


@dataclass(frozen=True)
class CredentialScope:
    """Unique isolation key for a stored credential.

    Every entry in the OS keyring is isolated by ``(provider, host, account)``
    so credentials for one host can never be reused against another host.

    Attributes:
        provider: Provider identifier (``github``, ``gitlab``, ``bitbucket``,
            ``r2``, ``server``).
        host: Normalized lowercase hostname (never includes scheme or path).
        account: Profile/account label (defaults to ``"default"``).
    """

    provider: AuthProvider
    host: str
    account: str = DEFAULT_ACCOUNT

    @property
    def service_name(self) -> str:
        """Keyring service identifier scoped to provider and host."""
        return f"ezcompiler:{self.provider}:{self.host}"


@dataclass(frozen=True)
class BackendHealth:
    """Availability and trust assessment of the active OS keyring backend.

    Attributes:
        backend_name: Fully-qualified class name of the resolved backend.
        trusted: True only when the backend is on the secure OS allowlist.
        available: True when the backend can be accessed in the current session.
        dpapi_enabled: True when the Windows DPAPI envelope wraps stored blobs.
        reason: Diagnostic explanation when unavailable or untrusted.
    """

    backend_name: str
    trusted: bool
    available: bool
    dpapi_enabled: bool = False
    reason: str = ""


@dataclass(frozen=True)
class ResolvedCredentials:
    """Resolved credentials for a single provider, host, and account.

    All sensitive fields (``secret``, ``access_key_id``, ``refresh_token``)
    are masked in ``__repr__`` and ``__str__``.
    """

    provider: AuthProvider
    host: str
    source: CredentialSource
    auth_method: AuthMethod
    account: str = DEFAULT_ACCOUNT
    username: str = ""
    secret: str = ""
    access_key_id: str = ""
    endpoint: str = ""
    refresh_token: str = ""
    expires_at: str = ""
    client_id: str = ""
    scopes: tuple[str, ...] = field(default_factory=tuple)

    def __repr__(self) -> str:
        secret_repr = _REDACTED if self.secret else ""
        key_id_repr = _REDACTED if self.access_key_id else ""
        refresh_repr = _REDACTED if self.refresh_token else ""
        return (
            "ResolvedCredentials("
            f"provider={self.provider!r}, "
            f"host={self.host!r}, "
            f"source={self.source!r}, "
            f"auth_method={self.auth_method!r}, "
            f"account={self.account!r}, "
            f"username={self.username!r}, "
            f"secret={secret_repr!r}, "
            f"access_key_id={key_id_repr!r}, "
            f"endpoint={self.endpoint!r}, "
            f"refresh_token={refresh_repr!r}, "
            f"expires_at={self.expires_at!r}"
            ")"
        )

    def __str__(self) -> str:
        return repr(self)

    @property
    def scope(self) -> CredentialScope:
        """Return the isolation scope of these credentials."""
        return CredentialScope(
            provider=self.provider,
            host=self.host,
            account=self.account,
        )

    def sensitive_values(self) -> tuple[str, ...]:
        """Return non-empty sensitive strings for log/error redaction."""
        return tuple(
            value
            for value in (self.secret, self.access_key_id, self.refresh_token)
            if value
        )

    def is_expired(
        self, now: datetime | None = None, *, leeway_seconds: int = 60
    ) -> bool:
        """Return True when ``expires_at`` is set and within ``leeway_seconds``."""
        if not self.expires_at:
            return False
        current = now or datetime.now(UTC)
        try:
            expiry = datetime.fromisoformat(self.expires_at)
        except ValueError:
            return True
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=UTC)
        return expiry <= current + timedelta(seconds=leeway_seconds)

    def to_storage_payload(self) -> dict[str, Any]:
        """Serialize into a compact dictionary for encrypted keyring storage."""
        payload: dict[str, Any] = {
            "v": 1,
            "auth_method": self.auth_method,
            "secret": self.secret,
        }
        if self.username:
            payload["username"] = self.username
        if self.access_key_id:
            payload["access_key_id"] = self.access_key_id
        if self.endpoint:
            payload["endpoint"] = self.endpoint
        if self.refresh_token:
            payload["refresh_token"] = self.refresh_token
        if self.expires_at:
            payload["expires_at"] = self.expires_at
        if self.client_id:
            payload["client_id"] = self.client_id
        if self.scopes:
            payload["scopes"] = list(self.scopes)
        return payload

    @classmethod
    def from_storage_payload(
        cls, scope: CredentialScope, data: dict[str, Any]
    ) -> ResolvedCredentials:
        """Reconstruct credentials from a decoded keyring payload."""
        raw_scopes = data.get("scopes") or ()
        scopes = tuple(str(item) for item in raw_scopes)
        return cls(
            provider=scope.provider,
            host=scope.host,
            source="keyring",
            auth_method=data["auth_method"],
            account=scope.account,
            username=str(data.get("username", "")),
            secret=str(data.get("secret", "")),
            access_key_id=str(data.get("access_key_id", "")),
            endpoint=str(data.get("endpoint", "")),
            refresh_token=str(data.get("refresh_token", "")),
            expires_at=str(data.get("expires_at", "")),
            client_id=str(data.get("client_id", "")),
            scopes=scopes,
        )


@dataclass(frozen=True)
class AuthIndexEntry:
    """Non-secret metadata describing one account stored in the OS keyring.

    This structure is safe to persist in the local auth index JSON file; it
    never contains tokens, passwords, access keys, or refresh tokens.
    """

    provider: AuthProvider
    host: str
    account: str
    auth_method: AuthMethod
    username: str = ""
    endpoint: str = ""
    active: bool = True
    updated_at: str = ""


@dataclass(frozen=True)
class AuthStatusEntry:
    """Status view for ``ezcompiler auth status`` (non-secret)."""

    provider: AuthProvider
    host: str
    account: str
    active: bool
    source: Literal["env", "keyring", "none"]
    auth_method: str = ""
    username: str = ""
    endpoint: str = ""
    has_refresh_token: bool = False
    expires_at: str = ""
    expired: bool = False


@dataclass(frozen=True)
class DeviceCodePrompt:
    """OAuth 2.0 Device Authorization Grant prompt details (RFC 8628).

    ``device_code`` is redacted from ``__repr__`` and ``__str__``.
    """

    provider: AuthProvider
    host: str
    device_code: str
    user_code: str
    verification_uri: str
    verification_uri_complete: str = ""
    expires_in: int = 900
    interval: int = 5
    client_id: str = ""
    scopes: tuple[str, ...] = field(default_factory=tuple)

    def __repr__(self) -> str:
        return (
            "DeviceCodePrompt("
            f"provider={self.provider!r}, "
            f"host={self.host!r}, "
            f"device_code={_REDACTED!r}, "
            f"user_code={self.user_code!r}, "
            f"verification_uri={self.verification_uri!r}, "
            f"expires_in={self.expires_in!r}, "
            f"interval={self.interval!r}"
            ")"
        )

    def __str__(self) -> str:
        return repr(self)
