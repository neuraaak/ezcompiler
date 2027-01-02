# ///////////////////////////////////////////////////////////////
# AUTH_SERVICE - Credential resolution and secure storage service
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Authentication and credential resolution service for EzCompiler.

Resolution order for every publish and upload operation:
    1. Explicit environment variables for the destination.
    2. Trusted OS credential store via ``CredentialStorePort`` (keyring).
    3. Explicit ``AuthError`` naming the required ``ezcompiler auth login``
       command and environment variables.

Partial or conflicting environment variables always fail loudly without
falling back to the keyring, preventing silent account mixing.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import json
import logging
import os
import re
import sys
import tempfile
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlparse

# Local imports
from .._types import AuthProvider, CredentialStorePort
from ..adapters import AuthClientFactory, CredentialStoreFactory
from ..shared import (
    AUTH_PROVIDERS,
    DEFAULT_ACCOUNT,
    DEFAULT_AUTH_HOSTS,
    AuthIndexEntry,
    AuthMethod,
    AuthStatusEntry,
    BackendHealth,
    CredentialScope,
    DeviceCodePrompt,
    ResolvedCredentials,
)
from ..shared.exceptions import (
    AuthError,
    CredentialValidationError,
    KeyringUnavailableError,
)

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

logger = logging.getLogger(__name__)

_CI_ENV_VARS: tuple[str, ...] = (
    "CI",
    "GITHUB_ACTIONS",
    "GITLAB_CI",
    "BITBUCKET_BUILD_NUMBER",
    "JENKINS_URL",
    "TF_BUILD",
    "BUILDKITE",
)

_TRUTHY_VALUES: frozenset[str] = frozenset({"1", "true", "yes", "on"})

_HOST_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_ACCOUNT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$")
_R2_ACCOUNT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,128}$")

_FORBIDDEN_INDEX_KEYS: frozenset[str] = frozenset(
    {
        "secret",
        "token",
        "password",
        "api_key",
        "access_key_id",
        "secret_access_key",
        "refresh_token",
    }
)

_PROVIDER_ENV_HINTS: dict[str, str] = {
    "github": "GITHUB_TOKEN (or GH_TOKEN)",
    "gitlab": "GITLAB_TOKEN (or CI_JOB_TOKEN in GitLab CI)",
    "bitbucket": ("BITBUCKET_EMAIL + BITBUCKET_API_TOKEN, or BITBUCKET_ACCESS_TOKEN"),
    "r2": "R2_ACCOUNT_ID (or R2_ENDPOINT), R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY",
    "server": (
        "EZCOMPILER_SERVER_API_KEY, or "
        "EZCOMPILER_SERVER_USERNAME + EZCOMPILER_SERVER_PASSWORD"
    ),
}

# ///////////////////////////////////////////////////////////////
# HELPERS - VALIDATION & NORMALIZATION
# ///////////////////////////////////////////////////////////////


def _validate_provider(provider: str) -> AuthProvider:
    """Normalize and validate an auth provider name."""
    normalized = provider.strip().lower()
    if normalized not in AUTH_PROVIDERS:
        raise CredentialValidationError(
            f"Unsupported authentication provider '{provider}'. "
            f"Supported providers: {', '.join(AUTH_PROVIDERS)}."
        )
    return cast("AuthProvider", normalized)


def _validate_account(account: str) -> str:
    """Validate an account/profile identifier."""
    cleaned = account.strip()
    if not cleaned or not _ACCOUNT_NAME_RE.fullmatch(cleaned):
        raise CredentialValidationError(
            f"Invalid account name '{account}'. Use 1-64 alphanumeric characters "
            "(letters, digits, '.', '_', '-', '@')."
        )
    return cleaned


def _parse_https_host(raw: str, *, allow_http: bool = False) -> str:
    """Extract and validate a canonical ``host[:port]`` from a host or URL."""
    text = raw.strip()
    if not text or any(ch.isspace() or ord(ch) < 32 for ch in text):
        raise CredentialValidationError(f"Invalid hostname: {raw!r}.")

    candidate = text if "://" in text else f"https://{text}"
    parsed = urlparse(candidate)

    allowed_schemes = ("https", "http") if allow_http else ("https",)
    if parsed.scheme.lower() not in allowed_schemes:
        raise CredentialValidationError(
            f"Insecure or unsupported scheme in host '{raw}'. HTTPS is required."
        )
    if parsed.username is not None or parsed.password is not None:
        raise CredentialValidationError(
            f"Host '{raw}' must not embed credentials (user:pass@)."
        )
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise CredentialValidationError(
            f"Host '{raw}' must not include a path, query, or fragment."
        )

    hostname = (parsed.hostname or "").lower().rstrip(".")
    if not hostname:
        raise CredentialValidationError(f"Missing hostname in '{raw}'.")

    labels = hostname.split(".")
    if not all(_HOST_LABEL_RE.fullmatch(label) for label in labels):
        raise CredentialValidationError(f"Malformed hostname '{raw}'.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise CredentialValidationError(f"Invalid port in host '{raw}'.") from exc

    return f"{hostname}:{port}" if port is not None else hostname


def _login_command_hint(provider: AuthProvider, host: str) -> str:
    """Return the exact CLI command to authenticate for ``(provider, host)``."""
    base = f"ezcompiler auth login {provider}"
    default_host = DEFAULT_AUTH_HOSTS[provider]
    if provider == "gitlab" and host != default_host:
        return f"{base} --hostname {host}"
    return base


def _env_value(env: Mapping[str, str], name: str) -> str:
    """Return trimmed non-empty value for environment variable ``name``."""
    return env.get(name, "").strip()


# ///////////////////////////////////////////////////////////////
# HELPERS - NON-SECRET ACCOUNT INDEX
# ///////////////////////////////////////////////////////////////


def _default_index_path() -> Path:
    """Return the platform-standard path for the non-secret auth index."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "ezcompiler" / "auth-index.json"
    if sys.platform == "darwin":
        return (
            Path.home()
            / "Library"
            / "Application Support"
            / "ezcompiler"
            / "auth-index.json"
        )
    xdg = os.environ.get("XDG_CONFIG_HOME")
    root = Path(xdg) if xdg else Path.home() / ".config"
    return root / "ezcompiler" / "auth-index.json"


def _load_index(index_path: Path) -> list[AuthIndexEntry]:
    """Load non-secret account metadata from ``index_path``."""
    if not index_path.is_file():
        return []
    try:
        raw = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AuthError(
            f"Cannot read authentication index at {index_path}: {exc}"
        ) from exc

    if not isinstance(raw, dict) or not isinstance(raw.get("accounts"), list):
        raise AuthError(f"Malformed authentication index at {index_path}.")

    entries: list[AuthIndexEntry] = []
    for item in raw["accounts"]:
        if not isinstance(item, dict):
            continue
        provider = _validate_provider(str(item.get("provider", "")))
        entries.append(
            AuthIndexEntry(
                provider=provider,
                host=str(item.get("host", DEFAULT_AUTH_HOSTS[provider])),
                account=str(item.get("account", DEFAULT_ACCOUNT)),
                auth_method=cast("AuthMethod", item.get("auth_method", "token")),
                username=str(item.get("username", "")),
                endpoint=str(item.get("endpoint", "")),
                active=bool(item.get("active", False)),
                updated_at=str(item.get("updated_at", "")),
            )
        )
    return entries


def _save_index(index_path: Path, entries: list[AuthIndexEntry]) -> None:
    """Atomically persist non-secret account metadata to ``index_path``."""
    serialized_accounts: list[dict[str, Any]] = []
    for entry in entries:
        record: dict[str, Any] = {
            "provider": entry.provider,
            "host": entry.host,
            "account": entry.account,
            "auth_method": entry.auth_method,
            "username": entry.username,
            "endpoint": entry.endpoint,
            "active": entry.active,
            "updated_at": entry.updated_at,
        }
        if _FORBIDDEN_INDEX_KEYS.intersection(record):
            raise AuthError("Refusing to write sensitive fields into auth index.")
        serialized_accounts.append(record)

    payload = json.dumps({"version": 1, "accounts": serialized_accounts}, indent=2)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".auth-index.", suffix=".tmp", dir=index_path.parent
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload + "\n")
        if os.name != "nt":
            os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, index_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


# ///////////////////////////////////////////////////////////////
# HELPERS - PER-PROVIDER ENVIRONMENT RESOLUTION
# ///////////////////////////////////////////////////////////////


def _resolve_github_env(
    host: str, env: Mapping[str, str]
) -> ResolvedCredentials | None:
    """Resolve GitHub credentials from ``GITHUB_TOKEN`` or ``GH_TOKEN``."""
    token = _env_value(env, "GITHUB_TOKEN") or _env_value(env, "GH_TOKEN")
    if not token:
        return None
    return ResolvedCredentials(
        provider="github",
        host=host,
        source="env",
        auth_method="token",
        secret=token,
    )


def _resolve_gitlab_env(
    host: str, env: Mapping[str, str]
) -> ResolvedCredentials | None:
    """Resolve GitLab credentials from ``GITLAB_TOKEN`` or ``CI_JOB_TOKEN``."""
    token = _env_value(env, "GITLAB_TOKEN")
    if token:
        return ResolvedCredentials(
            provider="gitlab",
            host=host,
            source="env",
            auth_method="token",
            secret=token,
            endpoint=f"https://{host}",
        )
    job_token = _env_value(env, "CI_JOB_TOKEN")
    if job_token:
        return ResolvedCredentials(
            provider="gitlab",
            host=host,
            source="env",
            auth_method="job_token",
            secret=job_token,
            endpoint=f"https://{host}",
        )
    return None


def _resolve_bitbucket_env(
    host: str, env: Mapping[str, str]
) -> ResolvedCredentials | None:
    """Resolve Bitbucket Cloud credentials from environment variables.

    Supports either:
    - Atlassian API token (Basic auth): ``BITBUCKET_EMAIL`` + ``BITBUCKET_API_TOKEN``
    - Repository/Project/Workspace Access Token (Bearer): ``BITBUCKET_ACCESS_TOKEN``

    Mixing both modes or supplying only half of the Basic pair fails loudly.
    """
    access_token = _env_value(env, "BITBUCKET_ACCESS_TOKEN")
    email = _env_value(env, "BITBUCKET_EMAIL")
    api_token = _env_value(env, "BITBUCKET_API_TOKEN")

    if access_token and (email or api_token):
        raise CredentialValidationError(
            "Conflicting Bitbucket environment variables: set either "
            "BITBUCKET_ACCESS_TOKEN (Bearer) or BITBUCKET_EMAIL + "
            "BITBUCKET_API_TOKEN (Basic), not both."
        )
    if access_token:
        return ResolvedCredentials(
            provider="bitbucket",
            host=host,
            source="env",
            auth_method="bearer",
            secret=access_token,
        )
    if email and api_token:
        return ResolvedCredentials(
            provider="bitbucket",
            host=host,
            source="env",
            auth_method="basic",
            username=email,
            secret=api_token,
        )
    if email or api_token:
        missing = "BITBUCKET_API_TOKEN" if email else "BITBUCKET_EMAIL"
        raise CredentialValidationError(
            f"Incomplete Bitbucket environment credentials: missing {missing}. "
            "Provide both BITBUCKET_EMAIL and BITBUCKET_API_TOKEN (or unset both "
            "to use the OS keyring)."
        )
    return None


def _resolve_r2_env(host: str, env: Mapping[str, str]) -> ResolvedCredentials | None:
    """Resolve Cloudflare R2 S3 credentials from environment variables.

    Any partial combination fails loudly instead of silently mixing with keyring.
    """
    endpoint_raw = _env_value(env, "R2_ENDPOINT")
    account_id = _env_value(env, "R2_ACCOUNT_ID")
    access_key = _env_value(env, "R2_ACCESS_KEY_ID")
    secret_key = _env_value(env, "R2_SECRET_ACCESS_KEY")

    if not any((endpoint_raw, account_id, access_key, secret_key)):
        return None

    missing: list[str] = []
    if not endpoint_raw and not account_id:
        missing.append("R2_ENDPOINT or R2_ACCOUNT_ID")
    if not access_key:
        missing.append("R2_ACCESS_KEY_ID")
    if not secret_key:
        missing.append("R2_SECRET_ACCESS_KEY")
    if missing:
        raise CredentialValidationError(
            "Incomplete Cloudflare R2 environment credentials: missing "
            f"{', '.join(missing)}. Set all required R2_* variables or unset "
            "them to use the OS keyring."
        )

    endpoint_url, resolved_host = AuthService.normalize_r2_endpoint(
        endpoint=endpoint_raw, account_id=account_id
    )
    return ResolvedCredentials(
        provider="r2",
        host=resolved_host or host,
        source="env",
        auth_method="s3_sigv4",
        access_key_id=access_key,
        secret=secret_key,
        endpoint=endpoint_url,
    )


def _resolve_server_env(
    host: str, env: Mapping[str, str]
) -> ResolvedCredentials | None:
    """Resolve generic HTTP server uploader credentials from env vars."""
    api_key = _env_value(env, "EZCOMPILER_SERVER_API_KEY")
    username = _env_value(env, "EZCOMPILER_SERVER_USERNAME")
    password = _env_value(env, "EZCOMPILER_SERVER_PASSWORD")

    if api_key:
        return ResolvedCredentials(
            provider="server",
            host=host,
            source="env",
            auth_method="bearer",
            username=username,
            secret=api_key,
        )
    if username and password:
        return ResolvedCredentials(
            provider="server",
            host=host,
            source="env",
            auth_method="basic",
            username=username,
            secret=password,
        )
    if username or password:
        missing = (
            "EZCOMPILER_SERVER_PASSWORD" if username else "EZCOMPILER_SERVER_USERNAME"
        )
        raise CredentialValidationError(
            f"Incomplete server environment credentials: missing {missing}."
        )
    return None


_ENV_RESOLVERS = {
    "github": _resolve_github_env,
    "gitlab": _resolve_gitlab_env,
    "bitbucket": _resolve_bitbucket_env,
    "r2": _resolve_r2_env,
    "server": _resolve_server_env,
}

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class AuthService:
    """Orchestrates credential resolution, host isolation, and OS keyring storage."""

    # ////////////////////////////////////////////////
    # ENVIRONMENT & HOST HELPERS
    # ////////////////////////////////////////////////

    @staticmethod
    def is_ci_environment(env: Mapping[str, str] | None = None) -> bool:
        """Return True when running inside a CI/CD environment."""
        source = os.environ if env is None else env
        for var in _CI_ENV_VARS:
            value = source.get(var, "").strip().lower()
            if value and value not in {"0", "false", "no"}:
                return True
        return False

    @staticmethod
    def is_keyring_disabled(env: Mapping[str, str] | None = None) -> bool:
        """Return True when ``EZCOMPILER_NO_KEYRING`` explicitly disables keyring."""
        source = os.environ if env is None else env
        return source.get("EZCOMPILER_NO_KEYRING", "").strip().lower() in _TRUTHY_VALUES

    @staticmethod
    def normalize_host(
        provider: str,
        host: str | None = None,
        *,
        env: Mapping[str, str] | None = None,
    ) -> str:
        """Return the canonical lowercase host for ``provider``.

        For ``gitlab``, falls back to ``GITLAB_URL`` when ``host`` is omitted.
        Rejects insecure schemes, embedded credentials, paths, or whitespace.
        """
        prov = _validate_provider(provider)
        source = os.environ if env is None else env

        raw_host = (host or "").strip()
        if not raw_host and prov == "gitlab":
            raw_host = _env_value(source, "GITLAB_URL")
        if not raw_host:
            return DEFAULT_AUTH_HOSTS[prov]
        if prov == "server" and raw_host == DEFAULT_AUTH_HOSTS["server"]:
            return raw_host
        return _parse_https_host(raw_host, allow_http=(prov == "server"))

    @staticmethod
    def normalize_r2_endpoint(
        *, endpoint: str = "", account_id: str = ""
    ) -> tuple[str, str]:
        """Validate and normalize an R2 S3 endpoint URL and its canonical host."""
        cleaned_endpoint = endpoint.strip().rstrip("/")
        if cleaned_endpoint:
            host = _parse_https_host(cleaned_endpoint, allow_http=False)
            return f"https://{host}", host
        cleaned_account = account_id.strip()
        if not cleaned_account or not _R2_ACCOUNT_ID_RE.fullmatch(cleaned_account):
            raise CredentialValidationError(
                "Invalid R2 account ID. Expected an alphanumeric Cloudflare account ID."
            )
        host = f"{cleaned_account.lower()}.r2.cloudflarestorage.com"
        return f"https://{host}", host

    @staticmethod
    def redact_text(text: str, secrets: Iterable[str]) -> str:
        """Scrub any known secret substring from ``text``."""
        redacted = text
        for secret in secrets:
            if secret:
                redacted = redacted.replace(secret, "***")
        return redacted

    # ////////////////////////////////////////////////
    # BACKEND HEALTH
    # ////////////////////////////////////////////////

    @staticmethod
    def check_backend(store: CredentialStorePort | None = None) -> BackendHealth:
        """Inspect availability and trustworthiness of the OS credential store."""
        active_store = store or CredentialStoreFactory.create_store()
        return active_store.check_backend()

    # ////////////////////////////////////////////////
    # CREDENTIAL RESOLUTION
    # ////////////////////////////////////////////////

    @staticmethod
    def resolve_credentials(
        provider: str,
        *,
        host: str | None = None,
        account: str | None = None,
        env: Mapping[str, str] | None = None,
        store: CredentialStorePort | None = None,
        index_path: Path | None = None,
        allow_keyring: bool = True,
    ) -> ResolvedCredentials:
        """Resolve credentials following the strict env -> keyring -> error order.

        Args:
            provider: Destination provider (``github``, ``gitlab``,
                ``bitbucket``, ``r2``, ``server``).
            host: Optional explicit hostname (e.g. ``gitgud.io`` for GitLab).
            account: Optional explicit stored account label (defaults to the
                active account for ``(provider, host)``).
            env: Environment mapping override (defaults to ``os.environ``).
            store: Optional ``CredentialStorePort`` override (testing seam).
            index_path: Optional auth index JSON path override (testing seam).
            allow_keyring: Set False to require environment variables only.

        Returns:
            ResolvedCredentials: Validated credential object with masked repr.

        Raises:
            CredentialValidationError: If env vars are partial or conflicting,
                or if the provider/host/account name is invalid.
            AuthError: If no credentials are available in env or keyring.
        """
        prov = _validate_provider(provider)
        env_map = os.environ if env is None else env
        normalized_host = AuthService.normalize_host(prov, host, env=env_map)

        # 1. Explicit environment variables win; partial/conflicting sets fail loudly.
        from_env = _ENV_RESOLVERS[prov](normalized_host, env_map)
        if from_env is not None:
            logger.info(
                "Resolved %s credentials for %s from environment",
                prov,
                normalized_host,
            )
            return from_env

        # 2. OS keyring (unless disabled explicitly or by EZCOMPILER_NO_KEYRING).
        if not allow_keyring or AuthService.is_keyring_disabled(env_map):
            raise AuthError(
                f"No {prov} credentials found in environment variables "
                f"({_PROVIDER_ENV_HINTS[prov]}), and keyring lookup is disabled."
            )

        resolved_index = index_path or _default_index_path()
        resolved_account = (
            _validate_account(account)
            if account is not None
            else AuthService._active_account(prov, normalized_host, resolved_index)
        )
        scope = CredentialScope(
            provider=prov,
            host=normalized_host,
            account=resolved_account,
        )

        active_store = store or CredentialStoreFactory.create_store()
        raw_secret = active_store.get_secret(scope.service_name, scope.account)
        if raw_secret is None:
            hint_cmd = _login_command_hint(prov, normalized_host)
            raise AuthError(
                f"No {prov} credentials found for host '{normalized_host}' "
                f"(account '{resolved_account}'). Run `{hint_cmd}` or export "
                f"{_PROVIDER_ENV_HINTS[prov]}."
            )

        credentials = AuthService._decode_stored_payload(scope, raw_secret)
        logger.info(
            "Resolved %s credentials for %s (account '%s') from OS keyring",
            prov,
            normalized_host,
            resolved_account,
        )
        return credentials

    # ////////////////////////////////////////////////
    # CREDENTIAL STORAGE & MULTI-ACCOUNT MANAGEMENT
    # ////////////////////////////////////////////////

    @staticmethod
    def store_credentials(
        credentials: ResolvedCredentials,
        *,
        set_active: bool = True,
        store: CredentialStorePort | None = None,
        index_path: Path | None = None,
    ) -> AuthIndexEntry:
        """Persist ``credentials`` in the OS keyring and update the non-secret index."""
        prov = _validate_provider(credentials.provider)
        normalized_host = AuthService.normalize_host(prov, credentials.host)
        account = _validate_account(credentials.account)
        if not credentials.secret:
            raise CredentialValidationError(
                f"Cannot store empty secret for {prov} ({normalized_host})."
            )

        scope = CredentialScope(provider=prov, host=normalized_host, account=account)
        payload = json.dumps(credentials.to_storage_payload(), separators=(",", ":"))

        active_store = store or CredentialStoreFactory.create_store()
        active_store.set_secret(scope.service_name, scope.account, payload)

        resolved_index = index_path or _default_index_path()
        entries = _load_index(resolved_index)
        now_iso = datetime.now(UTC).isoformat(timespec="seconds")

        updated_entries: list[AuthIndexEntry] = []
        has_active_for_scope = False
        for entry in entries:
            same_scope = entry.provider == prov and entry.host == normalized_host
            if same_scope and entry.account == account:
                continue
            if same_scope and set_active:
                updated_entries.append(
                    AuthIndexEntry(
                        provider=entry.provider,
                        host=entry.host,
                        account=entry.account,
                        auth_method=entry.auth_method,
                        username=entry.username,
                        endpoint=entry.endpoint,
                        active=False,
                        updated_at=entry.updated_at,
                    )
                )
            else:
                if same_scope and entry.active:
                    has_active_for_scope = True
                updated_entries.append(entry)

        new_entry = AuthIndexEntry(
            provider=prov,
            host=normalized_host,
            account=account,
            auth_method=credentials.auth_method,
            username=credentials.username,
            endpoint=credentials.endpoint,
            active=set_active or not has_active_for_scope,
            updated_at=now_iso,
        )
        updated_entries.append(new_entry)
        _save_index(resolved_index, updated_entries)
        logger.info(
            "Stored %s credentials for %s (account '%s')",
            prov,
            normalized_host,
            account,
        )
        return new_entry

    @staticmethod
    def delete_credentials(
        provider: str,
        *,
        host: str | None = None,
        account: str | None = None,
        store: CredentialStorePort | None = None,
        index_path: Path | None = None,
    ) -> bool:
        """Remove local credentials from the OS keyring and account index.

        Note: this only deletes the local credential. Remote token revocation
        must be performed in the provider's web settings.
        """
        prov = _validate_provider(provider)
        normalized_host = AuthService.normalize_host(prov, host)
        resolved_index = index_path or _default_index_path()
        resolved_account = (
            _validate_account(account)
            if account is not None
            else AuthService._active_account(prov, normalized_host, resolved_index)
        )
        scope = CredentialScope(
            provider=prov, host=normalized_host, account=resolved_account
        )

        active_store = store or CredentialStoreFactory.create_store()
        removed_secret = active_store.delete_secret(scope.service_name, scope.account)

        entries = _load_index(resolved_index)
        remaining: list[AuthIndexEntry] = []
        removed_index = False
        removed_was_active = False
        for entry in entries:
            if (
                entry.provider == prov
                and entry.host == normalized_host
                and entry.account == resolved_account
            ):
                removed_index = True
                removed_was_active = entry.active
                continue
            remaining.append(entry)

        if removed_index:
            if removed_was_active:
                remaining = AuthService._promote_first_remaining(
                    remaining, prov, normalized_host
                )
            _save_index(resolved_index, remaining)

        return removed_secret or removed_index

    @staticmethod
    def switch_account(
        provider: str,
        account: str,
        *,
        host: str | None = None,
        index_path: Path | None = None,
    ) -> AuthIndexEntry:
        """Switch the active stored account for ``(provider, host)``."""
        prov = _validate_provider(provider)
        normalized_host = AuthService.normalize_host(prov, host)
        target_account = _validate_account(account)
        resolved_index = index_path or _default_index_path()
        entries = _load_index(resolved_index)

        found: AuthIndexEntry | None = None
        updated: list[AuthIndexEntry] = []
        for entry in entries:
            if entry.provider == prov and entry.host == normalized_host:
                is_target = entry.account == target_account
                new_entry = AuthIndexEntry(
                    provider=entry.provider,
                    host=entry.host,
                    account=entry.account,
                    auth_method=entry.auth_method,
                    username=entry.username,
                    endpoint=entry.endpoint,
                    active=is_target,
                    updated_at=entry.updated_at,
                )
                if is_target:
                    found = new_entry
                updated.append(new_entry)
            else:
                updated.append(entry)

        if found is None:
            raise AuthError(
                f"Account '{target_account}' is not registered for {prov} "
                f"({normalized_host})."
            )
        _save_index(resolved_index, updated)
        return found

    @staticmethod
    def list_accounts(
        provider: str | None = None,
        *,
        host: str | None = None,
        index_path: Path | None = None,
    ) -> list[AuthIndexEntry]:
        """List non-secret metadata for stored accounts, optionally filtered."""
        resolved_index = index_path or _default_index_path()
        entries = _load_index(resolved_index)
        if provider is None:
            return entries
        prov = _validate_provider(provider)
        normalized_host = (
            AuthService.normalize_host(prov, host) if host is not None else None
        )
        return [
            entry
            for entry in entries
            if entry.provider == prov
            and (normalized_host is None or entry.host == normalized_host)
        ]

    @staticmethod
    def get_status(
        provider: str | None = None,
        *,
        host: str | None = None,
        env: Mapping[str, str] | None = None,
        store: CredentialStorePort | None = None,
        index_path: Path | None = None,
    ) -> list[AuthStatusEntry]:
        """Build a non-secret status summary across env and keyring."""
        env_map = os.environ if env is None else env
        providers: tuple[AuthProvider, ...] = (
            (_validate_provider(provider),)
            if provider is not None
            else cast("tuple[AuthProvider, ...]", AUTH_PROVIDERS)
        )
        resolved_index = index_path or _default_index_path()
        indexed = _load_index(resolved_index)
        active_store = store or CredentialStoreFactory.create_store()
        keyring_ok = (
            not AuthService.is_keyring_disabled(env_map)
            and active_store.check_backend().available
        )

        statuses: list[AuthStatusEntry] = []
        for prov in providers:
            statuses.extend(
                AuthService._status_for_provider(
                    prov,
                    host=host,
                    env_map=env_map,
                    indexed=indexed,
                    store=active_store if keyring_ok else None,
                )
            )
        return statuses

    @staticmethod
    def revocation_url(
        provider: str,
        *,
        host: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> str:
        """Return the provider web URL where tokens can be revoked remotely."""
        prov = _validate_provider(provider)
        normalized_host = AuthService.normalize_host(prov, host, env=env)
        return AuthClientFactory.revocation_url(prov, normalized_host)

    @staticmethod
    def ensure_writable_store(store: CredentialStorePort | None = None) -> None:
        """Raise ``KeyringUnavailableError`` when the OS vault cannot store secrets."""
        health = AuthService.check_backend(store=store)
        if not health.trusted or not health.available:
            raise KeyringUnavailableError(
                health.reason
                or f"OS credential store '{health.backend_name}' is unavailable."
            )

    @staticmethod
    def login_with_credentials(
        credentials: ResolvedCredentials,
        *,
        bucket: str | None = None,
        repo: str | None = None,
        set_active: bool = True,
        store: CredentialStorePort | None = None,
        auth_client: Any | None = None,
        index_path: Path | None = None,
    ) -> AuthIndexEntry:
        """Validate ``credentials`` remotely and persist them into the OS keyring."""
        active_store = store or CredentialStoreFactory.create_store()
        AuthService.ensure_writable_store(active_store)
        client = auth_client or AuthClientFactory.create_client()
        validated = client.validate_credentials(credentials, bucket=bucket, repo=repo)
        return AuthService.store_credentials(
            validated,
            set_active=set_active,
            store=active_store,
            index_path=index_path,
        )

    @staticmethod
    def start_device_login(
        provider: str,
        *,
        host: str | None = None,
        client_id: str | None = None,
        scopes: tuple[str, ...] = (),
        env: Mapping[str, str] | None = None,
        store: CredentialStorePort | None = None,
        auth_client: Any | None = None,
    ) -> DeviceCodePrompt:
        """Initiate an OAuth 2.0 Device Flow after verifying the OS keyring."""
        prov = _validate_provider(provider)
        normalized_host = AuthService.normalize_host(prov, host, env=env)
        active_store = store or CredentialStoreFactory.create_store()
        AuthService.ensure_writable_store(active_store)
        resolved_client_id = AuthClientFactory.resolve_oauth_client_id(
            prov, client_id, env=env
        )
        client = auth_client or AuthClientFactory.create_client()
        return client.start_device_flow(
            prov,
            host=normalized_host,
            client_id=resolved_client_id,
            scopes=scopes,
        )

    @staticmethod
    def complete_device_login(
        prompt: DeviceCodePrompt,
        *,
        account: str = DEFAULT_ACCOUNT,
        set_active: bool = True,
        store: CredentialStorePort | None = None,
        auth_client: Any | None = None,
        index_path: Path | None = None,
    ) -> AuthIndexEntry:
        """Poll ``prompt`` until authorized, validate, and persist into keyring."""
        active_store = store or CredentialStoreFactory.create_store()
        AuthService.ensure_writable_store(active_store)
        validated_account = _validate_account(account)
        client = auth_client or AuthClientFactory.create_client()
        credentials = client.poll_device_flow(prompt, account=validated_account)
        return AuthService.store_credentials(
            credentials,
            set_active=set_active,
            store=active_store,
            index_path=index_path,
        )

    @staticmethod
    def refresh_credentials(
        provider: str,
        *,
        host: str | None = None,
        account: str | None = None,
        store: CredentialStorePort | None = None,
        auth_client: Any | None = None,
        index_path: Path | None = None,
    ) -> AuthIndexEntry:
        """Refresh a stored OAuth credential in keyring using its refresh token."""
        prov = _validate_provider(provider)
        normalized_host = AuthService.normalize_host(prov, host)
        active_store = store or CredentialStoreFactory.create_store()
        AuthService.ensure_writable_store(active_store)
        resolved_index = index_path or _default_index_path()
        resolved_account = (
            _validate_account(account)
            if account is not None
            else AuthService._active_account(prov, normalized_host, resolved_index)
        )
        scope = CredentialScope(
            provider=prov, host=normalized_host, account=resolved_account
        )
        raw = active_store.get_secret(scope.service_name, scope.account)
        if raw is None:
            hint_cmd = _login_command_hint(prov, normalized_host)
            raise AuthError(
                f"No stored {prov} credentials found for '{normalized_host}' "
                f"(account '{resolved_account}'). Run `{hint_cmd}` first."
            )
        existing = AuthService._decode_stored_payload(scope, raw)
        client = auth_client or AuthClientFactory.create_client()
        refreshed = client.refresh_oauth_token(existing)
        return AuthService.store_credentials(
            refreshed,
            set_active=False,
            store=active_store,
            index_path=resolved_index,
        )

    @staticmethod
    def verify_active_credentials(
        provider: str,
        *,
        host: str | None = None,
        account: str | None = None,
        bucket: str | None = None,
        repo: str | None = None,
        env: Mapping[str, str] | None = None,
        store: CredentialStorePort | None = None,
        auth_client: Any | None = None,
        index_path: Path | None = None,
    ) -> ResolvedCredentials:
        """Resolve and remotely validate the active credentials for ``provider``."""
        creds = AuthService.resolve_credentials(
            provider,
            host=host,
            account=account,
            env=env,
            store=store,
            index_path=index_path,
        )
        client = auth_client or AuthClientFactory.create_client()
        return client.validate_credentials(creds, bucket=bucket, repo=repo)

    # ////////////////////////////////////////////////
    # PRIVATE HELPERS
    # ////////////////////////////////////////////////

    @staticmethod
    def _status_for_provider(
        prov: AuthProvider,
        *,
        host: str | None,
        env_map: Mapping[str, str],
        indexed: list[AuthIndexEntry],
        store: CredentialStorePort | None,
    ) -> list[AuthStatusEntry]:
        """Collect env and keyring status entries for one provider."""
        results: list[AuthStatusEntry] = []
        normalized_host = AuthService.normalize_host(prov, host, env=env_map)
        try:
            env_creds = _ENV_RESOLVERS[prov](normalized_host, env_map)
        except CredentialValidationError:
            env_creds = None

        if env_creds is not None:
            results.append(
                AuthStatusEntry(
                    provider=prov,
                    host=env_creds.host,
                    account="env",
                    active=True,
                    source="env",
                    auth_method=env_creds.auth_method,
                    username=env_creds.username,
                    endpoint=env_creds.endpoint,
                )
            )

        matching = [
            entry
            for entry in indexed
            if entry.provider == prov
            and (host is None or entry.host == normalized_host)
        ]
        for entry in matching:
            has_refresh = False
            expires_at = ""
            expired = False
            if store is not None:
                scope = CredentialScope(
                    provider=entry.provider, host=entry.host, account=entry.account
                )
                raw = store.get_secret(scope.service_name, scope.account)
                if raw is not None:
                    decoded = AuthService._decode_stored_payload(scope, raw)
                    has_refresh = bool(decoded.refresh_token)
                    expires_at = decoded.expires_at
                    expired = decoded.is_expired()
            results.append(
                AuthStatusEntry(
                    provider=entry.provider,
                    host=entry.host,
                    account=entry.account,
                    active=entry.active and env_creds is None,
                    source="keyring",
                    auth_method=entry.auth_method,
                    username=entry.username,
                    endpoint=entry.endpoint,
                    has_refresh_token=has_refresh,
                    expires_at=expires_at,
                    expired=expired,
                )
            )
        return results

    @staticmethod
    def _active_account(provider: AuthProvider, host: str, index_path: Path) -> str:
        """Return the active account label for ``(provider, host)``."""
        entries = _load_index(index_path)
        for entry in entries:
            if entry.provider == provider and entry.host == host and entry.active:
                return entry.account
        for entry in entries:
            if entry.provider == provider and entry.host == host:
                return entry.account
        return DEFAULT_ACCOUNT

    @staticmethod
    def _promote_first_remaining(
        entries: list[AuthIndexEntry], provider: AuthProvider, host: str
    ) -> list[AuthIndexEntry]:
        """Promote the first remaining account of ``(provider, host)`` to active."""
        promoted = False
        result: list[AuthIndexEntry] = []
        for entry in entries:
            if not promoted and entry.provider == provider and entry.host == host:
                promoted = True
                result.append(
                    AuthIndexEntry(
                        provider=entry.provider,
                        host=entry.host,
                        account=entry.account,
                        auth_method=entry.auth_method,
                        username=entry.username,
                        endpoint=entry.endpoint,
                        active=True,
                        updated_at=entry.updated_at,
                    )
                )
            else:
                result.append(entry)
        return result

    @staticmethod
    def _decode_stored_payload(scope: CredentialScope, raw: str) -> ResolvedCredentials:
        """Decode a JSON credential payload stored in the OS keyring."""
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise AuthError(
                f"Stored {scope.provider} credentials for '{scope.host}' "
                f"(account '{scope.account}') are corrupted. Re-authenticate with "
                f"`{_login_command_hint(scope.provider, scope.host)}`."
            ) from exc

        if not isinstance(data, dict) or not data.get("secret"):
            raise AuthError(
                f"Stored {scope.provider} credentials for '{scope.host}' "
                f"(account '{scope.account}') are incomplete. Re-authenticate with "
                f"`{_login_command_hint(scope.provider, scope.host)}`."
            )
        return ResolvedCredentials.from_storage_payload(scope, data)
