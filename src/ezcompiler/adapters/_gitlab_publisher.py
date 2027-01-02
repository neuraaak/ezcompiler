# ///////////////////////////////////////////////////////////////
# GITLAB_PUBLISHER - GitLab Releases publisher via GitLab REST API v4
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""GitLab publisher - Creates GitLab Releases directly via the GitLab REST API v4.

Supports both ``gitlab.com`` and self-hosted GitLab instances (e.g. ``gitgud.io``),
including nested subgroup paths (``group/subgroup/.../project``).

Atomic publication flow (no partial releases):
1. Stream every release binary to the project's Generic Package Registry via
   idempotent ``PUT``.
2. Create the GitLab Release last via ``POST /projects/:id/releases`` with
   ``assets.links`` pointing to the uploaded Generic Packages using
   ``direct_asset_path`` and ``link_type="package"``.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

# Local imports
from ..shared.exceptions import (
    HttpRequestError,
    PublishAuthError,
    PublishConflictError,
    PublishError,
)
from ._http_client import HttpResponse, _HttpClient
from .base_publisher import BasePublisher
from .http_client_factory import HttpClientFactory

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

DEFAULT_GITLAB_HOST = "gitlab.com"

_GITLAB_PATH_RE = re.compile(r"^[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+$")
_HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]{1,5})?$")
_GENERIC_PKG_DISALLOWED_RE = re.compile(r"[^A-Za-z0-9._-]+")
_GENERIC_VER_DISALLOWED_RE = re.compile(r"[^A-Za-z0-9._+-]+")

# ///////////////////////////////////////////////////////////////
# HELPERS
# ///////////////////////////////////////////////////////////////


def _normalize_package_name(repo: str) -> str:
    """Derive a valid GitLab Generic Package name from the project slug."""
    slug = repo.rsplit("/", 1)[-1]
    cleaned = _GENERIC_PKG_DISALLOWED_RE.sub("-", slug).strip(".-")
    return cleaned or "release"


def _normalize_package_version(tag: str) -> str:
    """Derive a valid GitLab Generic Package version from a release tag."""
    candidate = tag[1:] if tag.startswith(("v", "V")) and len(tag) > 1 else tag
    cleaned = _GENERIC_VER_DISALLOWED_RE.sub("-", candidate).strip(".-+")
    return cleaned or "0.0.0"


# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class GitLabPublisher(BasePublisher):
    """Publishes GitLab Releases via REST API v4 and Generic Package Registry.

    Args:
        config: Optional dict supporting:
            - ``repo`` (str): Project path (``namespace/project`` or
              ``group/subgroup/.../project``).
            - ``host`` (str): GitLab hostname (default: ``gitlab.com``).
            - ``credentials`` (ResolvedCredentials): Injected credentials.
            - ``auth_error`` (str): Deferred authentication error message.
            - ``http_client`` (_HttpClient): Optional HTTP client testing seam.
    """

    _provider_name = "gitlab"

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        super().__init__(config)
        self._project_verified = False
        self._default_branch: str | None = None
        self._missing_tags: set[str] = set()

    # ////////////////////////////////////////////////
    # PUBLIC METHODS
    # ////////////////////////////////////////////////

    def preflight(self) -> None:
        """Validate credentials and project access on the target GitLab instance."""
        host = self._validated_host()
        repo = self._validated_repo()
        client, headers, secrets = self._client_and_headers(host)
        encoded = quote(repo, safe="")
        response = self._request(
            client,
            "GET",
            f"https://{host}/api/v4/projects/{encoded}",
            headers=headers,
            context=f"checking project '{repo}' on '{host}'",
        )
        if response.status_code == 401:
            raise PublishAuthError(
                f"GitLab ({host}) authentication failed (HTTP 401). "
                f"Run `ezcompiler auth login gitlab --hostname {host}` "
                "or check GITLAB_TOKEN."
            )
        if response.status_code == 403:
            detail = response.safe_error_summary(secrets)
            raise PublishAuthError(
                f"GitLab ({host}) token lacks permission for '{repo}' ({detail}). "
                "Ensure the token grants the 'api' scope."
            )
        if response.status_code == 404:
            raise PublishError(
                f"GitLab project '{repo}' on '{host}' was not found or your "
                "token lacks access."
            )
        if not response.ok:
            detail = response.safe_error_summary(secrets)
            raise PublishError(
                f"GitLab preflight failed for '{repo}' on '{host}' ({detail})."
            )

        payload = self._json_dict(response, f"project '{repo}'")
        default_branch = payload.get("default_branch")
        if isinstance(default_branch, str) and default_branch.strip():
            self._default_branch = default_branch.strip()
        self._project_verified = True

    def exists(self, tag: str) -> bool:
        """Whether a GitLab Release already exists for ``tag``."""
        self._validate_tag(tag)
        host = self._validated_host()
        repo = self._validated_repo()
        client, headers, secrets = self._client_and_headers(host)
        encoded_project = quote(repo, safe="")
        encoded_tag = quote(tag, safe="")
        response = self._request(
            client,
            "GET",
            f"https://{host}/api/v4/projects/{encoded_project}/releases/{encoded_tag}",
            headers=headers,
            context=f"checking release '{tag}' on '{host}'",
        )
        if response.status_code == 200:
            return True
        if response.status_code == 404:
            # Never mistake an unreachable project or missing permissions for
            # an absent release.
            if not self._project_verified:
                self.preflight()
            return False
        if response.status_code in (401, 403):
            detail = response.safe_error_summary(secrets)
            raise PublishAuthError(
                f"Cannot verify release '{tag}' on '{host}/{repo}' ({detail})."
            )
        detail = response.safe_error_summary(secrets)
        raise PublishError(
            f"Cannot determine whether release '{tag}' exists on "
            f"'{host}/{repo}' ({detail}). "
            "Publication aborted so an existing release is not overwritten."
        )

    def get_tag_commit(self, tag: str) -> str | None:
        """Return the commit SHA for remote ``tag``, or ``None`` if absent."""
        self._validate_tag(tag)
        host = self._validated_host()
        repo = self._validated_repo()
        client, headers, secrets = self._client_and_headers(host)
        encoded_project = quote(repo, safe="")
        encoded_tag = quote(tag, safe="")
        response = self._request(
            client,
            "GET",
            f"https://{host}/api/v4/projects/{encoded_project}/repository/tags/{encoded_tag}",
            headers=headers,
            context=f"checking tag '{tag}' on '{host}'",
        )
        if response.status_code == 404:
            self._missing_tags.add(tag)
            return None
        if response.status_code in (401, 403):
            detail = response.safe_error_summary(secrets)
            raise PublishAuthError(
                f"Cannot inspect tag '{tag}' on '{host}/{repo}' ({detail})."
            )
        if not response.ok:
            detail = response.safe_error_summary(secrets)
            raise PublishError(
                f"Failed to inspect tag '{tag}' on '{host}/{repo}' ({detail})."
            )

        payload = self._json_dict(response, f"tag '{tag}'")
        commit = payload.get("commit")
        sha = str(commit.get("id") or "") if isinstance(commit, dict) else ""
        if not sha:
            raise PublishError(
                f"Unexpected GitLab tag payload for '{tag}' on '{host}/{repo}'."
            )
        self._missing_tags.discard(tag)
        return sha

    def commit_exists(self, commit: str) -> bool:
        """Return True when ``commit`` exists on the remote GitLab project."""
        sha = self._validate_commit(commit)
        host = self._validated_host()
        repo = self._validated_repo()
        client, headers, secrets = self._client_and_headers(host)
        encoded_project = quote(repo, safe="")
        response = self._request(
            client,
            "GET",
            f"https://{host}/api/v4/projects/{encoded_project}/repository/commits/{quote(sha, safe='')}",
            headers=headers,
            context=f"checking commit '{sha}' on '{host}'",
        )
        if response.status_code == 200:
            return True
        if response.status_code == 404:
            return False
        if response.status_code in (401, 403):
            detail = response.safe_error_summary(secrets)
            raise PublishAuthError(
                f"Cannot verify commit '{sha}' on '{host}/{repo}' ({detail})."
            )
        detail = response.safe_error_summary(secrets)
        raise PublishError(
            f"Failed to verify commit '{sha}' on '{host}/{repo}' ({detail})."
        )

    def publish(
        self,
        assets: list[Path],
        *,
        tag: str,
        title: str,
        notes: str | None = None,
        prerelease: bool = False,  # noqa: ARG002 - GitLab Releases has no prerelease flag
        draft: bool = False,
        target_commit: str | None = None,
        resume: bool = False,  # noqa: ARG002 - Generic Package PUTs are naturally idempotent
    ) -> str:
        """Upload assets to Generic Package Registry first, then create the Release."""
        self._validate_tag(tag)
        self._validate_assets(assets)
        if draft:
            raise PublishError(
                "GitLab Releases does not support draft releases. "
                "Remove `--draft` to publish."
            )
        if target_commit is not None:
            target_commit = self._validate_commit(target_commit)

        host = self._validated_host()
        repo = self._validated_repo()
        client, headers, secrets = self._client_and_headers(host)
        encoded_project = quote(repo, safe="")
        pkg_name = _normalize_package_name(repo)
        pkg_version = _normalize_package_version(tag)

        # Step 1: Stream all binaries into the Generic Package Registry BEFORE
        # creating the Release so a network failure never leaves a partial release.
        asset_links: list[dict[str, str]] = []
        for asset in assets:
            encoded_file = quote(asset.name, safe="")
            pkg_url = (
                f"https://{host}/api/v4/projects/{encoded_project}"
                f"/packages/generic/{quote(pkg_name, safe='')}"
                f"/{quote(pkg_version, safe='')}/{encoded_file}"
            )
            self._upload_generic_package(
                client=client,
                headers=headers,
                secrets=secrets,
                host=host,
                repo=repo,
                pkg_url=pkg_url,
                asset=asset,
            )
            asset_links.append(
                {
                    "name": asset.name,
                    "url": pkg_url,
                    "direct_asset_path": f"/{asset.name}",
                    "link_type": "package",
                }
            )

        # Step 2: Create the Release last, linking every uploaded package.
        body: dict[str, Any] = {
            "name": title,
            "tag_name": tag,
            "description": notes or "",
            "assets": {"links": asset_links},
        }
        if target_commit is not None:
            body["ref"] = target_commit
        elif tag in self._missing_tags and self._default_branch:
            body["ref"] = self._default_branch

        response = self._request(
            client,
            "POST",
            f"https://{host}/api/v4/projects/{encoded_project}/releases",
            headers=headers,
            json_body=body,
            context=f"creating release '{tag}' on '{host}'",
        )
        if response.status_code in (401, 403):
            detail = response.safe_error_summary(secrets)
            raise PublishAuthError(
                f"GitLab ({host}) refused release creation for '{tag}' on "
                f"'{repo}' ({detail}). Ensure the token grants the 'api' scope."
            )
        if response.status_code == 409:
            detail = response.safe_error_summary(secrets)
            raise PublishConflictError(
                f"Release '{tag}' already exists on '{host}/{repo}' ({detail})."
            )
        if not response.ok:
            detail = response.safe_error_summary(secrets)
            raise PublishError(
                f"Failed to create GitLab release '{tag}' on '{host}/{repo}' ({detail})."
            )

        payload = self._json_dict(response, f"created release '{tag}'")
        links = payload.get("_links")
        if (
            isinstance(links, dict)
            and isinstance(links.get("self"), str)
            and links["self"]
        ):
            return links["self"]
        return f"https://{host}/{repo}/-/releases/{quote(tag, safe='')}"

    def get_publisher_name(self) -> str:
        """Human-readable publisher name."""
        return "GitLab Releases"

    # ////////////////////////////////////////////////
    # PRIVATE HELPERS
    # ////////////////////////////////////////////////

    def _validated_host(self) -> str:
        """Return the normalized GitLab hostname."""
        raw = str(self._config.get("host") or DEFAULT_GITLAB_HOST).strip().lower()
        if "://" in raw or "/" in raw or "@" in raw or not _HOST_RE.fullmatch(raw):
            raise PublishError(
                f"Invalid GitLab host '{raw}'. Provide a bare hostname such as "
                "'gitlab.com' or 'gitgud.io'."
            )
        return raw

    def _validated_repo(self) -> str:
        """Return the validated GitLab project path (2+ segments)."""
        repo = self._require_repo()
        segments = repo.split("/")
        if not _GITLAB_PATH_RE.fullmatch(repo) or any(
            seg in (".", "..") for seg in segments
        ):
            raise PublishError(
                f"Invalid GitLab project path '{repo}'. "
                "Expected 'namespace/project' or 'group/subgroup/.../project'."
            )
        return repo

    def _client_and_headers(
        self, host: str
    ) -> tuple[_HttpClient, dict[str, str], tuple[str, ...]]:
        """Build or return the host-locked HTTP client and GitLab auth headers."""
        creds = self._require_credentials()
        token = creds.secret.strip()
        if not token:
            raise PublishAuthError(
                f"GitLab ({host}) credentials do not contain a token. "
                f"Run `ezcompiler auth login gitlab --hostname {host}` "
                "or export GITLAB_TOKEN."
            )
        secrets = (token,)
        custom_client = self._config.get("http_client")
        client = (
            custom_client
            if isinstance(custom_client, _HttpClient)
            else HttpClientFactory.create_client(
                allowed_hosts=(host,),
                secrets=secrets,
            )
        )
        headers: dict[str, str] = {"Accept": "application/json"}
        if creds.auth_method == "oauth_device":
            headers["Authorization"] = f"Bearer {token}"
        elif creds.auth_method == "job_token":
            headers["JOB-TOKEN"] = token
        else:
            headers["PRIVATE-TOKEN"] = token
        return client, headers, secrets

    def _request(
        self,
        client: _HttpClient,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        params: dict[str, Any] | None = None,
        json_body: Any | None = None,
        context: str,
    ) -> HttpResponse:
        """Execute an HTTP request and wrap transport errors in ``PublishError``."""
        try:
            return client.request(
                method,
                url,
                headers=headers,
                params=params,
                json_body=json_body,
            )
        except HttpRequestError as exc:
            raise PublishError(f"GitLab request failed while {context}: {exc}") from exc

    def _upload_generic_package(
        self,
        *,
        client: _HttpClient,
        headers: dict[str, str],
        secrets: tuple[str, ...],
        host: str,
        repo: str,
        pkg_url: str,
        asset: Path,
    ) -> None:
        """Stream one binary asset into the GitLab Generic Package Registry."""
        try:
            response = client.upload_file(
                "PUT",
                pkg_url,
                asset,
                headers=headers,
                params={"status": "default"},
                content_type="application/octet-stream",
                retry=True,
            )
        except HttpRequestError as exc:
            raise PublishError(
                f"Failed to upload '{asset.name}' to GitLab Generic Package Registry "
                f"on '{host}/{repo}': {exc}. No release was created; re-run to retry."
            ) from exc

        if response.status_code in (401, 403):
            detail = response.safe_error_summary(secrets)
            raise PublishAuthError(
                f"GitLab ({host}) refused package upload for '{asset.name}' on "
                f"'{repo}' ({detail}). Ensure the token has 'api' scope and the "
                "Package Registry is enabled."
            )
        if response.status_code == 404:
            detail = response.safe_error_summary(secrets)
            raise PublishError(
                f"GitLab Generic Package Registry endpoint returned 404 for "
                f"'{host}/{repo}' ({detail}). Verify that the Package Registry "
                "is enabled on this project/instance."
            )
        if not response.ok:
            detail = response.safe_error_summary(secrets)
            raise PublishError(
                f"Failed to upload '{asset.name}' to GitLab Generic Package Registry "
                f"on '{host}/{repo}' ({detail}). No release was created; re-run to retry."
            )

    @staticmethod
    def _json_dict(response: HttpResponse, context: str) -> dict[str, Any]:
        """Decode a JSON object response or raise ``PublishError``."""
        try:
            data = response.json()
        except HttpRequestError as exc:
            raise PublishError(f"Invalid GitLab JSON response for {context}.") from exc
        if not isinstance(data, dict):
            raise PublishError(f"Unexpected GitLab response format for {context}.")
        return data
