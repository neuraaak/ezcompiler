# ///////////////////////////////////////////////////////////////
# AUTH_CLIENT - Remote credential validation & OAuth Device Flow
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Provider-specific HTTP/S3 auth validation, OAuth Device Flow, and refresh.

All outbound HTTP requests go through the host-locked ``_HttpClient`` so
secrets are never sent to untrusted hosts or across redirects.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import dataclasses
import os
import re
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

# Third-party imports
import requests

# Local imports
from .._types import AuthProvider
from ..shared import DeviceCodePrompt, ResolvedCredentials
from ..shared.exceptions import (
    CredentialValidationError,
    HttpRequestError,
)
from ._http_client import _HttpClient

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

# Placeholder public client IDs for official ezcompiler OAuth / GitHub Apps.
# Overridable via --client-id or EZCOMPILER_GITHUB_CLIENT_ID / EZCOMPILER_GITLAB_CLIENT_ID.
DEFAULT_GITHUB_OAUTH_CLIENT_ID = ""
DEFAULT_GITLAB_OAUTH_CLIENT_ID = ""

GITHUB_API_HOST = "api.github.com"
GITHUB_WEB_HOST = "github.com"
GITHUB_API_VERSION = "2022-11-28"
BITBUCKET_API_HOST = "api.bitbucket.org"

_DEVICE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"
_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")

REVOCATION_URLS: dict[str, str] = {
    "github": "https://github.com/settings/tokens",
    "gitlab": "https://{host}/-/user_settings/personal_access_tokens",
    "bitbucket": "https://id.atlassian.com/manage-profile/security/api-tokens",
    "r2": "https://dash.cloudflare.com/",
    "server": "",
}

# ///////////////////////////////////////////////////////////////
# HELPERS
# ///////////////////////////////////////////////////////////////


def revocation_url(provider: str, host: str) -> str:
    """Return the provider's web URL for manual remote token revocation."""
    template = REVOCATION_URLS.get(provider, "")
    return template.format(host=host) if template else ""


def resolve_oauth_client_id(
    provider: AuthProvider,
    explicit: str | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> str:
    """Resolve the OAuth ``client_id`` from CLI option, env var, or default."""
    if provider not in ("github", "gitlab"):
        raise CredentialValidationError(
            f"OAuth Device Flow is not supported for '{provider}'. "
            "Authenticate with an API token instead."
        )
    if explicit and explicit.strip():
        return explicit.strip()
    source = os.environ if env is None else env
    if provider == "github":
        cid = (
            source.get("EZCOMPILER_GITHUB_CLIENT_ID", "").strip()
            or DEFAULT_GITHUB_OAUTH_CLIENT_ID
        )
        if not cid:
            raise CredentialValidationError(
                "GitHub OAuth Device Flow requires an OAuth/GitHub App client_id. "
                "Pass --client-id <id> or export EZCOMPILER_GITHUB_CLIENT_ID."
            )
        return cid
    cid = (
        source.get("EZCOMPILER_GITLAB_CLIENT_ID", "").strip()
        or DEFAULT_GITLAB_OAUTH_CLIENT_ID
    )
    if not cid:
        raise CredentialValidationError(
            "GitLab OAuth Device Flow requires an OAuth application client_id. "
            "Pass --client-id <id> or export EZCOMPILER_GITLAB_CLIENT_ID."
        )
    return cid


def _compute_expires_at(expires_in: Any) -> str:
    """Convert an ``expires_in`` seconds value to an ISO-8601 UTC timestamp."""
    if expires_in is None:
        return ""
    try:
        seconds = int(expires_in)
    except (TypeError, ValueError):
        return ""
    if seconds <= 0:
        return ""
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat(
        timespec="seconds"
    )


def _parse_scopes(raw: Any, fallback: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Parse a space- or comma-delimited OAuth scope string."""
    if isinstance(raw, str) and raw.strip():
        parts = [p for p in re.split(r"[\s,]+", raw.strip()) if p]
        return tuple(parts)
    return fallback


# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class _AuthClient:
    """Remote credential validator and OAuth Device Flow / refresh client.

    Args:
        session: Optional ``requests.Session`` override (testing seam).
        boto3_client_factory: Optional callable returning an S3 client for R2
            validation (testing seam).
        sleep_fn: Optional sleep callable for retry/polling loops.
        monotonic_fn: Optional monotonic clock callable for polling deadlines.
    """

    def __init__(
        self,
        *,
        session: requests.Session | None = None,
        boto3_client_factory: Callable[..., Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._session = session
        self._boto3_client_factory = boto3_client_factory
        self._sleep = sleep_fn
        self._monotonic = monotonic_fn

    def _http(
        self,
        allowed_hosts: tuple[str, ...],
        *,
        secrets: tuple[str, ...] = (),
        allow_http: bool = False,
    ) -> _HttpClient:
        """Build a host-locked ``_HttpClient`` bound to this auth client."""
        return _HttpClient(
            allowed_hosts,
            secrets=secrets,
            allow_http=allow_http,
            session=self._session,
            sleep_fn=self._sleep,
        )

    # ////////////////////////////////////////////////
    # REMOTE CREDENTIAL VALIDATION
    # ////////////////////////////////////////////////

    def validate_credentials(
        self,
        credentials: ResolvedCredentials,
        *,
        bucket: str | None = None,
        repo: str | None = None,
    ) -> ResolvedCredentials:
        """Validate ``credentials`` remotely before saving them to keyring.

        Returns a copy of ``credentials`` enriched with any confirmed identity
        (e.g. ``username``). Raises ``CredentialValidationError`` on failure.
        """
        provider = credentials.provider
        if provider == "github":
            return self._validate_github(credentials)
        if provider == "gitlab":
            return self._validate_gitlab(credentials)
        if provider == "bitbucket":
            return self._validate_bitbucket(credentials, repo=repo)
        if provider == "r2":
            return self._validate_r2(credentials, bucket=bucket)
        if provider == "server":
            return self._validate_server(credentials)
        raise CredentialValidationError(f"Unsupported provider: '{provider}'.")

    def _validate_github(self, credentials: ResolvedCredentials) -> ResolvedCredentials:
        """Validate a GitHub token against ``GET /user``."""
        client = self._http((GITHUB_API_HOST,), secrets=credentials.sensitive_values())
        try:
            response = client.request(
                "GET",
                f"https://{GITHUB_API_HOST}/user",
                headers={
                    "Accept": "application/vnd.github+json",
                    "Authorization": f"Bearer {credentials.secret}",
                    "X-GitHub-Api-Version": GITHUB_API_VERSION,
                },
            )
        except HttpRequestError as exc:
            raise CredentialValidationError(
                f"GitHub credential validation failed: {exc}"
            ) from exc

        if not response.ok:
            summary = response.safe_error_summary(credentials.sensitive_values())
            raise CredentialValidationError(
                f"GitHub rejected the token ({summary}). Check token validity and scopes."
            )
        payload = response.json()
        login = str(payload.get("login", "")) if isinstance(payload, dict) else ""
        if not login:
            raise CredentialValidationError(
                "GitHub validation response did not include a user login."
            )
        return dataclasses.replace(credentials, username=login)

    def _validate_gitlab(self, credentials: ResolvedCredentials) -> ResolvedCredentials:
        """Validate a GitLab token against ``GET /api/v4/user``."""
        host = credentials.host
        client = self._http((host,), secrets=credentials.sensitive_values())
        headers: dict[str, str] = {"Accept": "application/json"}
        if credentials.auth_method == "oauth_device":
            headers["Authorization"] = f"Bearer {credentials.secret}"
        elif credentials.auth_method == "job_token":
            headers["JOB-TOKEN"] = credentials.secret
        else:
            headers["PRIVATE-TOKEN"] = credentials.secret

        try:
            response = client.request(
                "GET",
                f"https://{host}/api/v4/user",
                headers=headers,
            )
        except HttpRequestError as exc:
            raise CredentialValidationError(
                f"GitLab ({host}) credential validation failed: {exc}"
            ) from exc

        if not response.ok:
            summary = response.safe_error_summary(credentials.sensitive_values())
            raise CredentialValidationError(
                f"GitLab ({host}) rejected the token ({summary}). "
                "Verify the token and ensure it has the 'api' scope."
            )
        payload = response.json()
        username = str(payload.get("username", "")) if isinstance(payload, dict) else ""
        if not username:
            raise CredentialValidationError(
                f"GitLab ({host}) validation response did not include a username."
            )
        return dataclasses.replace(
            credentials, username=username, endpoint=f"https://{host}"
        )

    def _validate_bitbucket(
        self, credentials: ResolvedCredentials, *, repo: str | None = None
    ) -> ResolvedCredentials:
        """Validate Bitbucket Cloud API Token (Basic) or Access Token (Bearer)."""
        client = self._http(
            (BITBUCKET_API_HOST,), secrets=credentials.sensitive_values()
        )
        if credentials.auth_method == "bearer":
            return self._validate_bitbucket_access_token(client, credentials, repo)
        return self._validate_bitbucket_api_token(client, credentials, repo)

    def _validate_bitbucket_api_token(
        self,
        client: _HttpClient,
        credentials: ResolvedCredentials,
        repo: str | None,
    ) -> ResolvedCredentials:
        """Validate Atlassian API Token (Basic auth email:token) via /2.0/user."""
        if not credentials.username:
            raise CredentialValidationError(
                "Bitbucket API token authentication requires your Atlassian account email."
            )
        auth = (credentials.username, credentials.secret)
        try:
            response = client.request(
                "GET",
                f"https://{BITBUCKET_API_HOST}/2.0/user",
                headers={"Accept": "application/json"},
                auth=auth,
            )
        except HttpRequestError as exc:
            raise CredentialValidationError(
                f"Bitbucket Cloud validation failed: {exc}"
            ) from exc

        if not response.ok:
            summary = response.safe_error_summary(credentials.sensitive_values())
            raise CredentialValidationError(
                f"Bitbucket Cloud rejected the email/API token pair ({summary}). "
                "Note: App Passwords were retired; use an Atlassian API token "
                "with your Atlassian account email."
            )
        if repo:
            self._check_bitbucket_repo_access(client, credentials, repo, auth=auth)
        return credentials

    def _validate_bitbucket_access_token(
        self,
        client: _HttpClient,
        credentials: ResolvedCredentials,
        repo: str | None,
    ) -> ResolvedCredentials:
        """Validate Bitbucket Repository/Project/Workspace Access Token (Bearer)."""
        if not repo or not _REPO_SLUG_RE.fullmatch(repo.strip()):
            raise CredentialValidationError(
                "Bitbucket Repository/Workspace Access Tokens cannot query /2.0/user. "
                "Pass --repo <workspace>/<repo> to validate access before storing."
            )
        self._check_bitbucket_repo_access(
            client,
            credentials,
            repo.strip(),
            headers={"Authorization": f"Bearer {credentials.secret}"},
        )
        return credentials

    def _check_bitbucket_repo_access(
        self,
        client: _HttpClient,
        credentials: ResolvedCredentials,
        repo: str,
        *,
        auth: tuple[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Verify read access to a Bitbucket repository slug."""
        if not _REPO_SLUG_RE.fullmatch(repo):
            raise CredentialValidationError(
                f"Invalid Bitbucket repository '{repo}'. Expected 'workspace/repo'."
            )
        ws, slug = repo.split("/", 1)
        req_headers = {"Accept": "application/json", **(headers or {})}
        try:
            response = client.request(
                "GET",
                f"https://{BITBUCKET_API_HOST}/2.0/repositories/"
                f"{quote(ws, safe='')}/{quote(slug, safe='')}",
                headers=req_headers,
                auth=auth,
            )
        except HttpRequestError as exc:
            raise CredentialValidationError(
                f"Bitbucket repository check failed: {exc}"
            ) from exc

        if not response.ok:
            summary = response.safe_error_summary(credentials.sensitive_values())
            raise CredentialValidationError(
                f"Bitbucket Cloud denied access to '{repo}' ({summary})."
            )

    def _validate_r2(
        self, credentials: ResolvedCredentials, *, bucket: str | None = None
    ) -> ResolvedCredentials:
        """Validate Cloudflare R2 S3 credentials via HeadBucket or ListBuckets."""
        if not credentials.endpoint or not credentials.access_key_id:
            raise CredentialValidationError(
                "R2 validation requires an endpoint (or account ID), "
                "access key ID, and secret access key."
            )
        s3_client = self._build_r2_client(credentials)
        try:
            if bucket:
                s3_client.head_bucket(Bucket=bucket)
            else:
                s3_client.list_buckets()
        except Exception as exc:  # noqa: BLE001
            self._handle_r2_validation_error(exc, bucket=bucket)
        return credentials

    def _build_r2_client(self, credentials: ResolvedCredentials) -> Any:
        """Construct a boto3 S3 client for R2 (lazy import, extra ``[r2]``)."""
        if self._boto3_client_factory is not None:
            return self._boto3_client_factory(
                "s3",
                endpoint_url=credentials.endpoint,
                aws_access_key_id=credentials.access_key_id,
                aws_secret_access_key=credentials.secret,
                region_name="auto",
            )
        try:
            import boto3  # noqa: PLC0415  # pyright: ignore[reportMissingImports]
        except ImportError as exc:
            raise CredentialValidationError(
                "boto3 is required to validate R2 credentials; install ezcompiler[r2]."
            ) from exc
        return boto3.client(
            "s3",
            endpoint_url=credentials.endpoint,
            aws_access_key_id=credentials.access_key_id,
            aws_secret_access_key=credentials.secret,
            region_name="auto",
        )

    @staticmethod
    def _handle_r2_validation_error(exc: Exception, *, bucket: str | None) -> None:
        """Translate boto3/S3 errors into actionable CredentialValidationError."""
        response = getattr(exc, "response", None)
        error_code = ""
        http_status = ""
        if isinstance(response, dict):
            err = response.get("Error", {})
            if isinstance(err, dict):
                error_code = str(err.get("Code", ""))
            meta = response.get("ResponseMetadata", {})
            if isinstance(meta, dict):
                http_status = str(meta.get("HTTPStatusCode", ""))

        if not bucket and (
            error_code in {"AccessDenied", "403"} or http_status == "403"
        ):
            raise CredentialValidationError(
                "R2 rejected ListBuckets (403 AccessDenied). Bucket-scoped "
                "Object Read & Write tokens cannot list all buckets; pass "
                "--bucket <bucket-name> to validate access to your target bucket."
            ) from exc
        detail = error_code or http_status or type(exc).__name__
        target = f" for bucket '{bucket}'" if bucket else ""
        raise CredentialValidationError(
            f"Cloudflare R2 credential validation failed{target} ({detail}). "
            "Check your account ID/endpoint, access key ID, secret access key, "
            "and bucket permissions."
        ) from exc

    def _validate_server(self, credentials: ResolvedCredentials) -> ResolvedCredentials:
        """Validate generic HTTP server credentials against ``/health`` if endpoint set."""
        if not credentials.endpoint:
            return credentials
        client = self._http(
            (credentials.host,),
            secrets=credentials.sensitive_values(),
            allow_http=True,
        )
        headers: dict[str, str] = {"Accept": "application/json"}
        auth: tuple[str, str] | None = None
        if credentials.auth_method == "bearer":
            headers["Authorization"] = f"Bearer {credentials.secret}"
        elif credentials.auth_method == "basic":
            auth = (credentials.username, credentials.secret)
        try:
            response = client.request(
                "GET",
                f"{credentials.endpoint.rstrip('/')}/health",
                headers=headers,
                auth=auth,
            )
        except HttpRequestError as exc:
            raise CredentialValidationError(
                f"Server credential validation failed: {exc}"
            ) from exc
        if not response.ok:
            summary = response.safe_error_summary(credentials.sensitive_values())
            raise CredentialValidationError(
                f"Upload server rejected credentials ({summary})."
            )
        return credentials

    # ////////////////////////////////////////////////
    # OAUTH 2.0 DEVICE AUTHORIZATION GRANT (RFC 8628)
    # ////////////////////////////////////////////////

    def start_device_flow(
        self,
        provider: AuthProvider,
        *,
        host: str,
        client_id: str,
        scopes: tuple[str, ...] = (),
    ) -> DeviceCodePrompt:
        """Initiate an OAuth 2.0 Device Flow for GitHub or GitLab (>= 17.1)."""
        if provider == "github":
            return self._start_github_device_flow(client_id, scopes)
        if provider == "gitlab":
            return self._start_gitlab_device_flow(host, client_id, scopes)
        raise CredentialValidationError(
            f"OAuth Device Flow is not supported for '{provider}'."
        )

    def _start_github_device_flow(
        self, client_id: str, scopes: tuple[str, ...]
    ) -> DeviceCodePrompt:
        """Request a device and user verification code from GitHub."""
        effective_scopes = scopes or ("repo",)
        client = self._http((GITHUB_WEB_HOST,))
        try:
            response = client.request(
                "POST",
                f"https://{GITHUB_WEB_HOST}/login/device/code",
                headers={"Accept": "application/json"},
                data={"client_id": client_id, "scope": " ".join(effective_scopes)},
            )
        except HttpRequestError as exc:
            raise CredentialValidationError(
                f"Failed to start GitHub OAuth Device Flow: {exc}"
            ) from exc

        if not response.ok:
            summary = response.safe_error_summary()
            raise CredentialValidationError(
                f"GitHub refused Device Flow initiation ({summary}). "
                "Verify that Device Flow is enabled for this client_id."
            )
        return self._parse_device_prompt(
            "github", GITHUB_WEB_HOST, client_id, effective_scopes, response.json()
        )

    def _start_gitlab_device_flow(
        self, host: str, client_id: str, scopes: tuple[str, ...]
    ) -> DeviceCodePrompt:
        """Request a device and user verification code from GitLab (>= 17.1)."""
        effective_scopes = scopes or ("api",)
        client = self._http((host,))
        try:
            response = client.request(
                "POST",
                f"https://{host}/oauth/authorize_device",
                headers={"Accept": "application/json"},
                data={"client_id": client_id, "scope": " ".join(effective_scopes)},
            )
        except HttpRequestError as exc:
            raise CredentialValidationError(
                f"Failed to start GitLab ({host}) OAuth Device Flow: {exc}"
            ) from exc

        if not response.ok:
            summary = response.safe_error_summary()
            raise CredentialValidationError(
                f"GitLab ({host}) refused Device Flow initiation ({summary}). "
                "Device Authorization Grant requires GitLab >= 17.1 and an OAuth "
                "application with device_code enabled."
            )
        return self._parse_device_prompt(
            "gitlab", host, client_id, effective_scopes, response.json()
        )

    @staticmethod
    def _parse_device_prompt(
        provider: AuthProvider,
        host: str,
        client_id: str,
        scopes: tuple[str, ...],
        payload: Any,
    ) -> DeviceCodePrompt:
        """Validate and convert an RFC 8628 device authorization response."""
        if not isinstance(payload, dict):
            raise CredentialValidationError(
                f"Unexpected Device Flow response from {provider} ({host})."
            )
        device_code = str(payload.get("device_code", ""))
        user_code = str(payload.get("user_code", ""))
        verification_uri = str(payload.get("verification_uri", ""))
        if not device_code or not user_code or not verification_uri:
            err = str(payload.get("error_description") or payload.get("error") or "")
            raise CredentialValidationError(
                f"Incomplete Device Flow response from {provider} ({host})"
                + (f": {err}" if err else ".")
            )
        return DeviceCodePrompt(
            provider=provider,
            host=host,
            device_code=device_code,
            user_code=user_code,
            verification_uri=verification_uri,
            verification_uri_complete=str(payload.get("verification_uri_complete", "")),
            expires_in=max(1, int(payload.get("expires_in", 900))),
            interval=max(1, int(payload.get("interval", 5))),
            client_id=client_id,
            scopes=scopes,
        )

    def poll_device_flow(
        self,
        prompt: DeviceCodePrompt,
        *,
        account: str = "default",
    ) -> ResolvedCredentials:
        """Poll the OAuth token endpoint until authorization succeeds or expires."""
        if prompt.provider == "github":
            token_url = f"https://{GITHUB_WEB_HOST}/login/oauth/access_token"
            allowed = (GITHUB_WEB_HOST,)
        elif prompt.provider == "gitlab":
            token_url = f"https://{prompt.host}/oauth/token"
            allowed = (prompt.host,)
        else:
            raise CredentialValidationError(
                f"OAuth Device Flow polling is not supported for '{prompt.provider}'."
            )

        client = self._http(allowed, secrets=(prompt.device_code,))
        interval = float(prompt.interval)
        deadline = self._monotonic() + float(prompt.expires_in)

        while self._monotonic() < deadline:
            self._sleep(interval)
            payload = self._poll_once(client, token_url, prompt)
            access_token = str(payload.get("access_token", ""))
            if access_token:
                creds = ResolvedCredentials(
                    provider=prompt.provider,
                    host=prompt.host,
                    source="keyring",
                    auth_method="oauth_device",
                    account=account,
                    secret=access_token,
                    endpoint=(
                        f"https://{prompt.host}" if prompt.provider == "gitlab" else ""
                    ),
                    refresh_token=str(payload.get("refresh_token", "")),
                    expires_at=_compute_expires_at(payload.get("expires_in")),
                    client_id=prompt.client_id,
                    scopes=_parse_scopes(payload.get("scope"), prompt.scopes),
                )
                return self.validate_credentials(creds)

            error = str(payload.get("error", ""))
            if error == "authorization_pending":
                continue
            if error == "slow_down":
                server_interval = payload.get("interval")
                interval = (
                    float(server_interval) if server_interval else (interval + 5.0)
                )
                continue
            self._raise_device_poll_error(prompt.provider, error, payload)

        raise CredentialValidationError(
            "Device authorization code expired before approval. "
            "Run `ezcompiler auth login` again."
        )

    @staticmethod
    def _poll_once(
        client: _HttpClient, token_url: str, prompt: DeviceCodePrompt
    ) -> dict[str, Any]:
        """Execute a single RFC 8628 token poll request."""
        try:
            response = client.request(
                "POST",
                token_url,
                headers={"Accept": "application/json"},
                data={
                    "client_id": prompt.client_id,
                    "device_code": prompt.device_code,
                    "grant_type": _DEVICE_GRANT_TYPE,
                },
            )
        except HttpRequestError as exc:
            raise CredentialValidationError(
                f"Device Flow polling failed for {prompt.provider}: {exc}"
            ) from exc

        payload = response.json()
        if not isinstance(payload, dict):
            raise CredentialValidationError(
                f"Unexpected token response during {prompt.provider} Device Flow."
            )
        return payload

    @staticmethod
    def _raise_device_poll_error(
        provider: str, error: str, payload: dict[str, Any]
    ) -> None:
        """Raise a clear CredentialValidationError for terminal RFC 8628 errors."""
        if error == "expired_token":
            raise CredentialValidationError(
                "Device authorization code expired. Run `ezcompiler auth login` again."
            )
        if error == "access_denied":
            raise CredentialValidationError(
                f"{provider} authorization was denied by the user."
            )
        detail = str(payload.get("error_description") or error or "unknown error")
        raise CredentialValidationError(
            f"{provider} OAuth Device Flow failed: {detail}"
        )

    # ////////////////////////////////////////////////
    # OAUTH TOKEN REFRESH
    # ////////////////////////////////////////////////

    def refresh_oauth_token(
        self, credentials: ResolvedCredentials
    ) -> ResolvedCredentials:
        """Refresh an expiring OAuth credential using its ``refresh_token``."""
        if not credentials.refresh_token:
            raise CredentialValidationError(
                f"Stored {credentials.provider} credentials for '{credentials.host}' "
                "do not include a refresh token. Re-authenticate with "
                "`ezcompiler auth login`."
            )
        if not credentials.client_id:
            raise CredentialValidationError(
                f"Stored {credentials.provider} credentials are missing client_id "
                "required for token refresh."
            )
        if credentials.provider == "github":
            token_url = f"https://{GITHUB_WEB_HOST}/login/oauth/access_token"
            allowed = (GITHUB_WEB_HOST,)
        elif credentials.provider == "gitlab":
            token_url = f"https://{credentials.host}/oauth/token"
            allowed = (credentials.host,)
        else:
            raise CredentialValidationError(
                f"Token refresh is not supported for '{credentials.provider}'."
            )

        client = self._http(allowed, secrets=credentials.sensitive_values())
        try:
            response = client.request(
                "POST",
                token_url,
                headers={"Accept": "application/json"},
                data={
                    "client_id": credentials.client_id,
                    "grant_type": "refresh_token",
                    "refresh_token": credentials.refresh_token,
                },
            )
        except HttpRequestError as exc:
            raise CredentialValidationError(
                f"OAuth token refresh failed for {credentials.provider}: {exc}"
            ) from exc

        payload = response.json()
        if not isinstance(payload, dict) or not payload.get("access_token"):
            summary = response.safe_error_summary(credentials.sensitive_values())
            raise CredentialValidationError(
                f"{credentials.provider} rejected token refresh ({summary}). "
                "Re-authenticate with `ezcompiler auth login`."
            )
        refreshed = dataclasses.replace(
            credentials,
            secret=str(payload["access_token"]),
            refresh_token=str(
                payload.get("refresh_token") or credentials.refresh_token
            ),
            expires_at=_compute_expires_at(payload.get("expires_in")),
            scopes=_parse_scopes(payload.get("scope"), credentials.scopes),
        )
        return self.validate_credentials(refreshed)
