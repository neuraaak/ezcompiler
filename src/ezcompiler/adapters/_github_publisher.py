# ///////////////////////////////////////////////////////////////
# GITHUB_PUBLISHER - GitHub Releases publisher via GitHub REST API
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""GitHub publisher - Creates GitHub Releases directly via the GitHub REST API.

Uses the host-locked ``_HttpClient`` restricted to ``api.github.com`` and
``uploads.github.com``. Releases are created as drafts first, assets are
streamed directly from disk, and the release is finalized with ``PATCH`` only
after all uploads succeed — preventing partial public releases.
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

GITHUB_API_HOST = "api.github.com"
GITHUB_UPLOADS_HOST = "uploads.github.com"
GITHUB_API_BASE = f"https://{GITHUB_API_HOST}"
GITHUB_API_VERSION = "2022-11-28"

_OWNER_REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
_MAX_TAG_DEREF_DEPTH = 5

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class GitHubPublisher(BasePublisher):
    """Publishes GitHub Releases via the GitHub REST API.

    Args:
        config: Optional dict supporting:
            - ``repo`` (str): Target ``owner/repo``.
            - ``credentials`` (ResolvedCredentials): Injected credentials.
            - ``auth_error`` (str): Deferred authentication error message.
            - ``http_client`` (_HttpClient): Optional HTTP client testing seam.
    """

    _provider_name = "github"

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        super().__init__(config)
        self._repo_verified = False

    # ////////////////////////////////////////////////
    # PUBLIC METHODS
    # ////////////////////////////////////////////////

    def preflight(self) -> None:
        """Validate credentials and repository write access on GitHub."""
        repo = self._validated_repo()
        client, headers, secrets = self._client_and_headers()
        response = self._request(
            client,
            "GET",
            f"{GITHUB_API_BASE}/repos/{repo}",
            headers=headers,
            context=f"checking repository '{repo}'",
        )
        if response.status_code == 401:
            raise PublishAuthError(
                "GitHub authentication failed (HTTP 401). "
                "Run `ezcompiler auth login github` or check GITHUB_TOKEN."
            )
        if response.status_code == 403:
            detail = response.safe_error_summary(secrets)
            raise PublishAuthError(
                f"GitHub token lacks permission for '{repo}' ({detail}). "
                "Ensure the token grants Contents: Read and write."
            )
        if response.status_code == 404:
            raise PublishError(
                f"GitHub repository '{repo}' was not found or your token lacks access."
            )
        if not response.ok:
            detail = response.safe_error_summary(secrets)
            raise PublishError(f"GitHub preflight failed for '{repo}' ({detail}).")

        payload = self._json_dict(response, f"repository '{repo}'")
        permissions = payload.get("permissions")
        if isinstance(permissions, dict) and permissions.get("push") is False:
            raise PublishAuthError(
                f"GitHub token does not have push permission on '{repo}'. "
                "Ensure the token grants Contents: Read and write."
            )
        self._repo_verified = True

    def exists(self, tag: str) -> bool:
        """Whether a published GitHub Release already exists for ``tag``."""
        self._validate_tag(tag)
        repo = self._validated_repo()
        client, headers, secrets = self._client_and_headers()
        encoded_tag = quote(tag, safe="")
        response = self._request(
            client,
            "GET",
            f"{GITHUB_API_BASE}/repos/{repo}/releases/tags/{encoded_tag}",
            headers=headers,
            context=f"checking release '{tag}'",
        )
        if response.status_code == 200:
            return True
        if response.status_code == 404:
            # Never mistake an unreachable repository or invalid permission
            # 404 for an absent release.
            if not self._repo_verified:
                self.preflight()
            return False
        if response.status_code in (401, 403):
            detail = response.safe_error_summary(secrets)
            raise PublishAuthError(
                f"Cannot verify release '{tag}' on '{repo}' ({detail})."
            )
        detail = response.safe_error_summary(secrets)
        raise PublishError(
            f"Cannot determine whether release '{tag}' exists on '{repo}' ({detail}). "
            "Publication aborted so an existing release is not overwritten."
        )

    def get_tag_commit(self, tag: str) -> str | None:
        """Return the commit SHA for remote ``tag`` (dereferencing annotated tags)."""
        self._validate_tag(tag)
        repo = self._validated_repo()
        client, headers, secrets = self._client_and_headers()
        encoded_tag = quote(tag, safe="/")
        response = self._request(
            client,
            "GET",
            f"{GITHUB_API_BASE}/repos/{repo}/git/ref/tags/{encoded_tag}",
            headers=headers,
            context=f"checking tag '{tag}'",
        )
        if response.status_code == 404:
            return None
        if response.status_code in (401, 403):
            detail = response.safe_error_summary(secrets)
            raise PublishAuthError(
                f"Cannot inspect tag '{tag}' on '{repo}' ({detail})."
            )
        if not response.ok:
            detail = response.safe_error_summary(secrets)
            raise PublishError(f"Failed to inspect tag '{tag}' on '{repo}' ({detail}).")

        payload = self._json_dict(response, f"tag ref '{tag}'")
        obj = payload.get("object")
        if not isinstance(obj, dict):
            raise PublishError(
                f"Unexpected GitHub ref payload for tag '{tag}' on '{repo}'."
            )
        return self._dereference_tag_object(client, headers, secrets, repo, tag, obj)

    def commit_exists(self, commit: str) -> bool:
        """Return True when ``commit`` exists in the remote GitHub repository."""
        sha = self._validate_commit(commit)
        repo = self._validated_repo()
        client, headers, secrets = self._client_and_headers()
        response = self._request(
            client,
            "GET",
            f"{GITHUB_API_BASE}/repos/{repo}/commits/{quote(sha, safe='')}",
            headers=headers,
            context=f"checking commit '{sha}'",
        )
        if response.status_code == 200:
            return True
        if response.status_code in (404, 422):
            return False
        if response.status_code in (401, 403):
            detail = response.safe_error_summary(secrets)
            raise PublishAuthError(
                f"Cannot verify commit '{sha}' on '{repo}' ({detail})."
            )
        detail = response.safe_error_summary(secrets)
        raise PublishError(f"Failed to verify commit '{sha}' on '{repo}' ({detail}).")

    def publish(
        self,
        assets: list[Path],
        *,
        tag: str,
        title: str,
        notes: str | None = None,
        prerelease: bool = False,
        draft: bool = False,
        target_commit: str | None = None,
        resume: bool = False,
    ) -> str:
        """Create (or resume) a GitHub Release atomically via draft -> upload -> publish."""
        self._validate_tag(tag)
        self._validate_assets(assets)
        if target_commit is not None:
            target_commit = self._validate_commit(target_commit)
        repo = self._validated_repo()
        client, headers, secrets = self._client_and_headers()

        release_data, already_uploaded = self._prepare_draft_release(
            client=client,
            headers=headers,
            secrets=secrets,
            repo=repo,
            assets=assets,
            tag=tag,
            title=title,
            notes=notes,
            prerelease=prerelease,
            target_commit=target_commit,
            resume=resume,
        )

        release_id = release_data.get("id")
        raw_upload_url = str(release_data.get("upload_url") or "")
        if not release_id or not raw_upload_url:
            raise PublishError(
                f"GitHub did not return an id or upload_url for draft release '{tag}'."
            )
        upload_base = raw_upload_url.split("{", 1)[0]
        try:
            client.validate_url(upload_base)
        except HttpRequestError as exc:
            raise PublishError(
                f"Refused unsafe GitHub upload_url for draft release '{tag}': {exc}"
            ) from exc

        for asset in assets:
            if asset.name in already_uploaded:
                continue
            self._upload_asset(
                client=client,
                headers=headers,
                secrets=secrets,
                repo=repo,
                release_id=release_id,
                upload_base=upload_base,
                asset=asset,
            )

        if draft:
            return str(release_data.get("html_url") or "")

        final_data = self._finalize_release(
            client=client,
            headers=headers,
            secrets=secrets,
            repo=repo,
            release_id=release_id,
            tag=tag,
        )
        return str(final_data.get("html_url") or release_data.get("html_url") or "")

    def get_publisher_name(self) -> str:
        """Human-readable publisher name."""
        return "GitHub Releases"

    # ////////////////////////////////////////////////
    # PRIVATE HELPERS
    # ////////////////////////////////////////////////

    def _validated_repo(self) -> str:
        """Return ``owner/repo`` after validating its syntax."""
        repo = self._require_repo()
        if not _OWNER_REPO_RE.fullmatch(repo):
            raise PublishError(
                f"Invalid GitHub repository '{repo}'. Expected 'owner/repo'."
            )
        return repo

    def _client_and_headers(
        self,
    ) -> tuple[_HttpClient, dict[str, str], tuple[str, ...]]:
        """Build or return the host-locked HTTP client and GitHub auth headers."""
        creds = self._require_credentials()
        token = creds.secret.strip()
        if not token:
            raise PublishAuthError(
                "GitHub credentials do not contain a token. "
                "Run `ezcompiler auth login github` or export GITHUB_TOKEN."
            )
        secrets = (token,)
        custom_client = self._config.get("http_client")
        client = (
            custom_client
            if isinstance(custom_client, _HttpClient)
            else HttpClientFactory.create_client(
                allowed_hosts=(GITHUB_API_HOST, GITHUB_UPLOADS_HOST),
                secrets=secrets,
            )
        )
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": GITHUB_API_VERSION,
            "Authorization": f"Bearer {token}",
        }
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
            raise PublishError(f"GitHub request failed while {context}: {exc}") from exc

    @staticmethod
    def _json_dict(response: HttpResponse, context: str) -> dict[str, Any]:
        """Decode a JSON object response or raise ``PublishError``."""
        try:
            data = response.json()
        except HttpRequestError as exc:
            raise PublishError(f"Invalid GitHub JSON response for {context}.") from exc
        if not isinstance(data, dict):
            raise PublishError(f"Unexpected GitHub response format for {context}.")
        return data

    def _dereference_tag_object(
        self,
        client: _HttpClient,
        headers: dict[str, str],
        secrets: tuple[str, ...],
        repo: str,
        tag: str,
        obj: dict[str, Any],
    ) -> str:
        """Follow annotated tag objects until the underlying commit SHA is reached."""
        current = obj
        for _ in range(_MAX_TAG_DEREF_DEPTH):
            obj_type = str(current.get("type") or "")
            sha = str(current.get("sha") or "")
            if obj_type == "commit" and sha:
                return sha
            if obj_type != "tag" or not sha:
                raise PublishError(
                    f"Tag '{tag}' on '{repo}' points to unsupported object type '{obj_type}'."
                )
            response = self._request(
                client,
                "GET",
                f"{GITHUB_API_BASE}/repos/{repo}/git/tags/{quote(sha, safe='')}",
                headers=headers,
                context=f"dereferencing annotated tag '{tag}'",
            )
            if not response.ok:
                detail = response.safe_error_summary(secrets)
                raise PublishError(
                    f"Failed to dereference annotated tag '{tag}' on '{repo}' ({detail})."
                )
            tag_payload = self._json_dict(response, f"annotated tag '{tag}'")
            nested = tag_payload.get("object")
            if not isinstance(nested, dict):
                raise PublishError(
                    f"Unexpected GitHub annotated tag payload for '{tag}' on '{repo}'."
                )
            current = nested
        raise PublishError(
            f"Annotated tag '{tag}' on '{repo}' exceeded maximum dereference depth."
        )

    def _find_draft_release(
        self,
        client: _HttpClient,
        headers: dict[str, str],
        secrets: tuple[str, ...],
        repo: str,
        tag: str,
    ) -> dict[str, Any] | None:
        """Return an existing draft release matching ``tag``, if any."""
        try:
            pages = client.iter_link_pages(
                f"{GITHUB_API_BASE}/repos/{repo}/releases",
                headers=headers,
                params={"per_page": 100},
            )
            for page in pages:
                if page.status_code in (401, 403):
                    detail = page.safe_error_summary(secrets)
                    raise PublishAuthError(
                        f"Cannot list releases on '{repo}' ({detail})."
                    )
                if not page.ok:
                    detail = page.safe_error_summary(secrets)
                    raise PublishError(
                        f"Failed to list releases on '{repo}' ({detail})."
                    )
                items = page.json()
                if not isinstance(items, list):
                    raise PublishError(
                        f"Unexpected GitHub releases list format for '{repo}'."
                    )
                for item in items:
                    if (
                        isinstance(item, dict)
                        and item.get("draft") is True
                        and item.get("tag_name") == tag
                    ):
                        return item
        except HttpRequestError as exc:
            raise PublishError(
                f"GitHub request failed while checking draft releases on '{repo}': {exc}"
            ) from exc
        return None

    def _prepare_draft_release(
        self,
        *,
        client: _HttpClient,
        headers: dict[str, str],
        secrets: tuple[str, ...],
        repo: str,
        assets: list[Path],
        tag: str,
        title: str,
        notes: str | None,
        prerelease: bool,
        target_commit: str | None,
        resume: bool,
    ) -> tuple[dict[str, Any], set[str]]:
        """Either reuse an existing draft (with ``resume=True``) or create a new draft."""
        existing = self._find_draft_release(client, headers, secrets, repo, tag)
        if existing is not None:
            draft_id = existing.get("id")
            if not resume:
                raise PublishConflictError(
                    f"A draft release for '{tag}' already exists on '{repo}' "
                    f"(id={draft_id}). Re-run with `--resume` to finish uploading "
                    "assets, or delete the draft on GitHub first."
                )
            already_uploaded = self._reconcile_draft_assets(
                client=client,
                headers=headers,
                secrets=secrets,
                repo=repo,
                draft_release=existing,
                assets=assets,
            )
            return existing, already_uploaded

        body: dict[str, Any] = {
            "tag_name": tag,
            "name": title,
            "draft": True,
            "prerelease": prerelease,
        }
        if notes is None:
            body["generate_release_notes"] = True
        else:
            body["body"] = notes
        if target_commit is not None:
            body["target_commitish"] = target_commit

        response = self._request(
            client,
            "POST",
            f"{GITHUB_API_BASE}/repos/{repo}/releases",
            headers=headers,
            json_body=body,
            context=f"creating draft release '{tag}'",
        )
        if response.status_code in (401, 403):
            detail = response.safe_error_summary(secrets)
            raise PublishAuthError(
                f"GitHub refused draft release creation for '{tag}' on '{repo}' ({detail})."
            )
        if response.status_code == 422:
            detail = response.safe_error_summary(secrets)
            if "already_exists" in response.body.decode("utf-8", errors="ignore"):
                raise PublishConflictError(
                    f"Release '{tag}' already exists on '{repo}' ({detail})."
                )
            raise PublishError(
                f"GitHub rejected release '{tag}' on '{repo}' ({detail})."
            )
        if not response.ok:
            detail = response.safe_error_summary(secrets)
            raise PublishError(
                f"Failed to create draft release '{tag}' on '{repo}' ({detail})."
            )

        return self._json_dict(response, f"draft release '{tag}'"), set()

    def _reconcile_draft_assets(
        self,
        *,
        client: _HttpClient,
        headers: dict[str, str],
        secrets: tuple[str, ...],
        repo: str,
        draft_release: dict[str, Any],
        assets: list[Path],
    ) -> set[str]:
        """Inspect draft assets, deleting incomplete or mismatched ones."""
        local_sizes = {asset.name: asset.stat().st_size for asset in assets}
        uploaded: set[str] = set()
        remote_assets = draft_release.get("assets")
        if not isinstance(remote_assets, list):
            return uploaded

        for item in remote_assets:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "")
            state = str(item.get("state") or "")
            asset_id = item.get("id")
            remote_size = item.get("size")

            if (
                name in local_sizes
                and state == "uploaded"
                and remote_size == local_sizes[name]
            ):
                uploaded.add(name)
                continue

            if asset_id is not None and (state != "uploaded" or name in local_sizes):
                del_resp = self._request(
                    client,
                    "DELETE",
                    f"{GITHUB_API_BASE}/repos/{repo}/releases/assets/{asset_id}",
                    headers=headers,
                    context=f"removing incomplete draft asset '{name}'",
                )
                if not del_resp.ok and del_resp.status_code != 404:
                    detail = del_resp.safe_error_summary(secrets)
                    raise PublishError(
                        f"Failed to remove stale draft asset '{name}' on '{repo}' ({detail})."
                    )
        return uploaded

    def _upload_asset(
        self,
        *,
        client: _HttpClient,
        headers: dict[str, str],
        secrets: tuple[str, ...],
        repo: str,
        release_id: Any,
        upload_base: str,
        asset: Path,
    ) -> None:
        """Stream a single binary asset to ``uploads.github.com``."""
        try:
            response = client.upload_file(
                "POST",
                upload_base,
                asset,
                headers=headers,
                params={"name": asset.name},
                content_type="application/octet-stream",
                retry=False,
            )
        except HttpRequestError as exc:
            raise PublishError(
                f"Failed to upload asset '{asset.name}' to '{repo}': {exc}. "
                f"Draft release (id={release_id}) was left unpublished; "
                "re-run with `--resume` to continue."
            ) from exc

        if not response.ok:
            detail = response.safe_error_summary(secrets)
            raise PublishError(
                f"Failed to upload asset '{asset.name}' to '{repo}' ({detail}). "
                f"Draft release (id={release_id}) was left unpublished; "
                "re-run with `--resume` to continue."
            )

    def _finalize_release(
        self,
        *,
        client: _HttpClient,
        headers: dict[str, str],
        secrets: tuple[str, ...],
        repo: str,
        release_id: Any,
        tag: str,
    ) -> dict[str, Any]:
        """Publish a completed draft release via ``PATCH {"draft": False}``."""
        response = self._request(
            client,
            "PATCH",
            f"{GITHUB_API_BASE}/repos/{repo}/releases/{release_id}",
            headers=headers,
            json_body={"draft": False},
            context=f"publishing draft release '{tag}'",
        )
        if not response.ok:
            detail = response.safe_error_summary(secrets)
            raise PublishError(
                f"All assets were uploaded, but finalizing draft release '{tag}' "
                f"(id={release_id}) on '{repo}' failed ({detail}). "
                "Re-run with `--resume` to publish the draft."
            )
        return self._json_dict(response, f"finalized release '{tag}'")
