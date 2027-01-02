# ///////////////////////////////////////////////////////////////
# BITBUCKET_PUBLISHER - Bitbucket Cloud Downloads REST publisher
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Bitbucket Cloud publisher - Versioned releases via Bitbucket Downloads REST 2.0.

Bitbucket Cloud has no native Release object and ``POST /downloads`` silently
overwrites existing filenames. This adapter implements a safe, atomic,
versioned publication protocol:

1. Verify credentials, repository access, and the 1 GB per-file limit upfront.
2. List existing Downloads (paginated) and refuse silent overwrites:
   - Existing ``release-<tag>.json`` -> ``PublishConflictError``.
   - Existing binary without ``release-<tag>.json`` -> incomplete release
     detected (refused by default; reconciled when ``resume=True``).
3. Stream each binary via ``multipart/form-data`` (one file per ``POST``).
4. Upload immutable ``release-<tag>.json`` manifest (acts as release commit).
5. For non-draft, non-prerelease versions strictly newer than existing
   ``latest.json`` (using :class:`packaging.version.Version`), upload
   ``latest.json`` last. Reading existing ``latest.json`` strips all auth
   headers before following Bitbucket's ``302`` redirect to S3.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import hashlib
import io
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

# Third-party imports
from packaging.version import InvalidVersion, Version

# Local imports
from ..shared.exceptions import (
    HttpRequestError,
    PublishAuthError,
    PublishConflictError,
    PublishError,
)
from ._http_client import (
    UPLOAD_TIMEOUT,
    HttpResponse,
    MultipartFileBody,
    _HttpClient,
)
from .base_publisher import BasePublisher
from .http_client_factory import HttpClientFactory

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

BITBUCKET_API_HOST = "api.bitbucket.org"
BITBUCKET_WEB_HOST = "bitbucket.org"
BITBUCKET_API_BASE = f"https://{BITBUCKET_API_HOST}/2.0"
BITBUCKET_MAX_FILE_BYTES = 1_000_000_000  # 1 GB Bitbucket Cloud Downloads limit
MANIFEST_SCHEMA_VERSION = 1
LATEST_MANIFEST_NAME = "latest.json"

_WORKSPACE_REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
_HASH_CHUNK_SIZE = 1024 * 1024
_MAX_DOWNLOAD_PAGES = 50

# ///////////////////////////////////////////////////////////////
# HELPERS
# ///////////////////////////////////////////////////////////////


def manifest_filename(tag: str) -> str:
    """Return the immutable manifest filename for ``tag`` (e.g. ``release-v2.9.1.json``)."""
    safe_tag = tag.strip().replace("/", "-")
    return f"release-{safe_tag}.json"


def _sha256_file(path: Path) -> str:
    """Compute hex SHA-256 digest of ``path`` in streaming chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def _is_newer_version(candidate: str, current: str) -> bool:
    """Return True when ``candidate`` is strictly greater than ``current``."""
    try:
        return Version(candidate) > Version(current)
    except InvalidVersion:
        return candidate > current


# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class BitbucketPublisher(BasePublisher):
    """Publishes versioned releases to Bitbucket Cloud Downloads via REST 2.0.

    Args:
        config: Optional dict supporting:
            - ``repo`` (str): Target ``workspace/repo_slug``.
            - ``project_name`` (str): Project display name for manifests.
            - ``version`` (str): Project version string for manifests.
            - ``credentials`` (ResolvedCredentials): Injected credentials
              (Atlassian API token Basic or Repo/Workspace Access Token Bearer).
            - ``auth_error`` (str): Deferred authentication error message.
            - ``http_client`` (_HttpClient): Optional API HTTP client seam.
            - ``redirect_session``: Optional ``requests.Session`` seam for
              unauthenticated S3 redirect fetches when reading ``latest.json``.
    """

    _provider_name = "bitbucket"

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        super().__init__(config)
        self._repo_verified = False
        self._main_branch: str | None = None

    # ////////////////////////////////////////////////
    # PUBLIC METHODS
    # ////////////////////////////////////////////////

    def preflight(self) -> None:
        """Validate credentials and repository access on Bitbucket Cloud."""
        repo = self._validated_repo()
        client, headers, auth, secrets = self._client_and_auth()
        response = self._request(
            client,
            "GET",
            f"{BITBUCKET_API_BASE}/repositories/{repo}",
            headers=headers,
            auth=auth,
            context=f"checking Bitbucket repository '{repo}'",
        )
        if response.status_code == 401:
            raise PublishAuthError(
                "Bitbucket Cloud authentication failed (HTTP 401). "
                "App Passwords were retired; run `ezcompiler auth login bitbucket` "
                "with an Atlassian API token (email + token) or Access Token, "
                "or check BITBUCKET_EMAIL / BITBUCKET_API_TOKEN / BITBUCKET_ACCESS_TOKEN."
            )
        if response.status_code == 403:
            detail = response.safe_error_summary(secrets)
            raise PublishAuthError(
                f"Bitbucket credentials lack permission for '{repo}' ({detail}). "
                "Ensure the token grants repository write permission."
            )
        if response.status_code == 404:
            raise PublishError(
                f"Bitbucket repository '{repo}' was not found or your credentials lack access."
            )
        if not response.ok:
            detail = response.safe_error_summary(secrets)
            raise PublishError(f"Bitbucket preflight failed for '{repo}' ({detail}).")

        payload = self._json_dict(response, f"repository '{repo}'")
        mainbranch = payload.get("mainbranch")
        if isinstance(mainbranch, dict):
            name = mainbranch.get("name")
            if isinstance(name, str) and name.strip():
                self._main_branch = name.strip()
        self._repo_verified = True

    def exists(self, tag: str) -> bool:
        """Whether ``release-<tag>.json`` already exists in Bitbucket Downloads."""
        self._validate_tag(tag)
        repo = self._validated_repo()
        client, headers, auth, secrets = self._client_and_auth()
        if not self._repo_verified:
            self.preflight()
        downloads = self._list_downloads(client, headers, auth, secrets, repo)
        return manifest_filename(tag) in downloads

    def get_tag_commit(self, tag: str) -> str | None:
        """Return the commit SHA pointed to by remote ``tag``, or ``None``."""
        self._validate_tag(tag)
        repo = self._validated_repo()
        client, headers, auth, secrets = self._client_and_auth()
        response = self._request(
            client,
            "GET",
            f"{BITBUCKET_API_BASE}/repositories/{repo}/refs/tags/{quote(tag, safe='')}",
            headers=headers,
            auth=auth,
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

        payload = self._json_dict(response, f"tag '{tag}'")
        target = payload.get("target")
        sha = str(target.get("hash") or "") if isinstance(target, dict) else ""
        if not sha:
            raise PublishError(
                f"Unexpected Bitbucket tag payload for '{tag}' on '{repo}'."
            )
        return sha

    def commit_exists(self, commit: str) -> bool:
        """Return True when ``commit`` exists on the Bitbucket repository."""
        sha = self._validate_commit(commit)
        repo = self._validated_repo()
        client, headers, auth, secrets = self._client_and_auth()
        response = self._request(
            client,
            "GET",
            f"{BITBUCKET_API_BASE}/repositories/{repo}/commit/{quote(sha, safe='')}",
            headers=headers,
            auth=auth,
            context=f"checking commit '{sha}'",
        )
        if response.status_code == 200:
            return True
        if response.status_code == 404:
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
        """Upload binaries, immutable version manifest, and optional ``latest.json``."""
        self._validate_tag(tag)
        self._validate_assets(assets)
        if target_commit is not None:
            target_commit = self._validate_commit(target_commit)
        self._validate_file_sizes(assets)

        repo = self._validated_repo()
        client, headers, auth, secrets = self._client_and_auth()
        manifest_name = manifest_filename(tag)

        # Check existing Downloads to prevent silent overwrites and detect
        # interrupted previous runs.
        existing_downloads = self._list_downloads(client, headers, auth, secrets, repo)
        if manifest_name in existing_downloads:
            raise PublishConflictError(
                f"Release manifest '{manifest_name}' already exists in Bitbucket "
                f"Downloads for '{repo}'. Delete it or change version."
            )

        already_uploaded = self._reconcile_existing_assets(
            client=client,
            headers=headers,
            auth=auth,
            secrets=secrets,
            repo=repo,
            tag=tag,
            manifest_name=manifest_name,
            assets=assets,
            existing_downloads=existing_downloads,
            resume=resume,
        )

        # Ensure the Git tag exists remotely and capture its commit SHA for
        # the immutable manifest (creating the tag if absent via --create-tag).
        commit_sha = self._ensure_remote_tag(
            client=client,
            headers=headers,
            auth=auth,
            secrets=secrets,
            repo=repo,
            tag=tag,
            target_commit=target_commit,
        )

        downloads_url = f"{BITBUCKET_API_BASE}/repositories/{repo}/downloads"

        # Step A: Stream each missing binary (one file per POST to isolate failures).
        for asset in assets:
            if asset.name in already_uploaded:
                continue
            self._upload_binary(
                client=client,
                headers=headers,
                auth=auth,
                secrets=secrets,
                repo=repo,
                downloads_url=downloads_url,
                manifest_name=manifest_name,
                asset=asset,
            )

        # Step B: Upload immutable versioned manifest `release-<tag>.json`.
        version_str = self._resolved_version(tag)
        project_name = str(
            self._config.get("project_name") or repo.split("/", 1)[1]
        ).strip()
        published_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        manifest_doc = self._build_version_manifest(
            repo=repo,
            project_name=project_name,
            version=version_str,
            tag=tag,
            commit=commit_sha,
            title=title,
            notes=notes,
            prerelease=prerelease,
            draft=draft,
            published_at=published_at,
            assets=assets,
        )
        self._upload_json_blob(
            client=client,
            headers=headers,
            auth=auth,
            secrets=secrets,
            repo=repo,
            downloads_url=downloads_url,
            filename=manifest_name,
            payload=manifest_doc,
        )

        # Step C: Update `latest.json` ONLY for non-draft, non-prerelease
        # versions strictly greater than any existing `latest.json`.
        page_url = f"https://{BITBUCKET_WEB_HOST}/{repo}/downloads/"
        if not prerelease and not draft:
            should_update_latest = True
            if LATEST_MANIFEST_NAME in existing_downloads:
                current_latest = self._fetch_existing_latest_version(
                    client=client,
                    headers=headers,
                    auth=auth,
                    repo=repo,
                )
                if current_latest and not _is_newer_version(
                    version_str, current_latest
                ):
                    should_update_latest = False

            if should_update_latest:
                latest_doc = {
                    "schema_version": MANIFEST_SCHEMA_VERSION,
                    "version": version_str,
                    "tag": tag,
                    "commit": commit_sha,
                    "manifest": manifest_name,
                    "published_at": published_at,
                    "page_url": page_url,
                }
                self._upload_json_blob(
                    client=client,
                    headers=headers,
                    auth=auth,
                    secrets=secrets,
                    repo=repo,
                    downloads_url=downloads_url,
                    filename=LATEST_MANIFEST_NAME,
                    payload=latest_doc,
                )

        return page_url

    def get_publisher_name(self) -> str:
        """Human-readable publisher name."""
        return "Bitbucket Cloud Downloads"

    # ////////////////////////////////////////////////
    # PRIVATE HELPERS
    # ////////////////////////////////////////////////

    def _validated_repo(self) -> str:
        """Return ``workspace/repo_slug`` after syntax validation."""
        repo = self._require_repo()
        if not _WORKSPACE_REPO_RE.fullmatch(repo):
            raise PublishError(
                f"Invalid Bitbucket repository '{repo}'. Expected 'workspace/repo'."
            )
        return repo

    def _resolved_version(self, tag: str) -> str:
        """Return the semantic version string for manifests."""
        configured = str(self._config.get("version") or "").strip()
        if configured:
            return configured
        return tag[1:] if tag.startswith(("v", "V")) and len(tag) > 1 else tag

    @staticmethod
    def _validate_file_sizes(assets: list[Path]) -> None:
        """Reject any asset exceeding Bitbucket Cloud's 1 GB Downloads limit."""
        for asset in assets:
            size = asset.stat().st_size
            if size > BITBUCKET_MAX_FILE_BYTES:
                raise PublishError(
                    f"Asset '{asset.name}' ({size:,} bytes) exceeds Bitbucket "
                    "Cloud's 1 GB per-file Downloads upload limit."
                )

    def _client_and_auth(
        self,
    ) -> tuple[
        _HttpClient,
        dict[str, str],
        tuple[str, str] | None,
        tuple[str, ...],
    ]:
        """Build or return the host-locked client and Bitbucket auth headers/tuple."""
        creds = self._require_credentials()
        secret = creds.secret.strip()
        if not secret:
            raise PublishAuthError(
                "Bitbucket credentials do not contain a token. "
                "Run `ezcompiler auth login bitbucket` or export "
                "BITBUCKET_EMAIL + BITBUCKET_API_TOKEN (or BITBUCKET_ACCESS_TOKEN)."
            )
        secrets = (secret,)
        custom_client = self._config.get("http_client")
        client = (
            custom_client
            if isinstance(custom_client, _HttpClient)
            else HttpClientFactory.create_client(
                allowed_hosts=(BITBUCKET_API_HOST,),
                secrets=secrets,
            )
        )
        headers: dict[str, str] = {"Accept": "application/json"}
        if creds.auth_method == "bearer":
            headers["Authorization"] = f"Bearer {secret}"
            return client, headers, None, secrets

        email = creds.username.strip()
        if not email:
            raise PublishAuthError(
                "Bitbucket API token authentication requires your Atlassian account email "
                "(BITBUCKET_EMAIL or `ezcompiler auth login bitbucket --email ...`)."
            )
        return client, headers, (email, secret), secrets

    def _request(
        self,
        client: _HttpClient,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        auth: tuple[str, str] | None,
        params: dict[str, Any] | None = None,
        json_body: Any | None = None,
        allow_redirect_status: bool = False,
        context: str,
    ) -> HttpResponse:
        """Execute an HTTP request and wrap transport errors in ``PublishError``."""
        try:
            return client.request(
                method,
                url,
                headers=headers,
                auth=auth,
                params=params,
                json_body=json_body,
                allow_redirect_status=allow_redirect_status,
            )
        except HttpRequestError as exc:
            raise PublishError(
                f"Bitbucket request failed while {context}: {exc}"
            ) from exc

    def _list_downloads(
        self,
        client: _HttpClient,
        headers: dict[str, str],
        auth: tuple[str, str] | None,
        secrets: tuple[str, ...],
        repo: str,
    ) -> dict[str, dict[str, Any]]:
        """Return a mapping of filename -> metadata for all Bitbucket Downloads."""
        items: dict[str, dict[str, Any]] = {}
        next_url: str | None = f"{BITBUCKET_API_BASE}/repositories/{repo}/downloads"
        params: dict[str, Any] | None = {"pagelen": 100}

        for _ in range(_MAX_DOWNLOAD_PAGES):
            if not next_url:
                break
            response = self._request(
                client,
                "GET",
                next_url,
                headers=headers,
                auth=auth,
                params=params,
                context=f"listing Downloads for '{repo}'",
            )
            params = None
            if response.status_code in (401, 403):
                detail = response.safe_error_summary(secrets)
                raise PublishAuthError(
                    f"Cannot list Bitbucket Downloads for '{repo}' ({detail})."
                )
            if not response.ok:
                detail = response.safe_error_summary(secrets)
                raise PublishError(
                    f"Failed to list Bitbucket Downloads for '{repo}' ({detail})."
                )

            payload = self._json_dict(response, f"Downloads listing for '{repo}'")
            values = payload.get("values")
            if not isinstance(values, list):
                raise PublishError(
                    f"Unexpected Bitbucket Downloads listing format for '{repo}'."
                )
            for entry in values:
                if isinstance(entry, dict):
                    name = str(entry.get("name") or "")
                    if name:
                        items[name] = entry
            raw_next = payload.get("next")
            next_url = (
                str(raw_next).strip()
                if isinstance(raw_next, str) and raw_next.strip()
                else None
            )

        return items

    def _reconcile_existing_assets(
        self,
        *,
        client: _HttpClient,
        headers: dict[str, str],
        auth: tuple[str, str] | None,
        secrets: tuple[str, ...],
        repo: str,
        tag: str,
        manifest_name: str,
        assets: list[Path],
        existing_downloads: dict[str, dict[str, Any]],
        resume: bool,
    ) -> set[str]:
        """Prevent silent overwrites; with ``resume=True``, reconcile partial uploads."""
        collisions = [asset for asset in assets if asset.name in existing_downloads]
        if not collisions:
            return set()

        if not resume:
            names = ", ".join(asset.name for asset in collisions)
            raise PublishConflictError(
                f"Incomplete Bitbucket release detected for '{tag}' on '{repo}': "
                f"file(s) already exist in Downloads ({names}) without "
                f"'{manifest_name}'. Re-run with `--resume` to reconcile and "
                "finish publishing, or delete those files first."
            )

        reused: set[str] = set()
        for asset in collisions:
            remote_entry = existing_downloads[asset.name]
            remote_size = remote_entry.get("size")
            local_size = asset.stat().st_size
            if remote_size == local_size:
                reused.add(asset.name)
                continue
            # Delete mismatched/corrupted file before re-uploading cleanly.
            del_resp = self._request(
                client,
                "DELETE",
                f"{BITBUCKET_API_BASE}/repositories/{repo}/downloads/{quote(asset.name, safe='')}",
                headers=headers,
                auth=auth,
                context=f"removing incomplete Download '{asset.name}'",
            )
            if not del_resp.ok and del_resp.status_code != 404:
                detail = del_resp.safe_error_summary(secrets)
                raise PublishError(
                    f"Failed to remove mismatched Download '{asset.name}' "
                    f"on '{repo}' ({detail})."
                )
        return reused

    def _ensure_remote_tag(
        self,
        *,
        client: _HttpClient,
        headers: dict[str, str],
        auth: tuple[str, str] | None,
        secrets: tuple[str, ...],
        repo: str,
        tag: str,
        target_commit: str | None,
    ) -> str:
        """Return the remote tag's commit SHA, creating the tag if absent."""
        existing_sha = self.get_tag_commit(tag)
        if existing_sha is not None:
            return existing_sha

        commit_sha = target_commit
        if commit_sha is None:
            commit_sha = self._resolve_main_branch_commit(
                client=client,
                headers=headers,
                auth=auth,
                secrets=secrets,
                repo=repo,
            )

        create_resp = self._request(
            client,
            "POST",
            f"{BITBUCKET_API_BASE}/repositories/{repo}/refs/tags",
            headers=headers,
            auth=auth,
            json_body={"name": tag, "target": {"hash": commit_sha}},
            context=f"creating remote tag '{tag}'",
        )
        if create_resp.status_code in (401, 403):
            detail = create_resp.safe_error_summary(secrets)
            raise PublishAuthError(
                f"Bitbucket refused creating tag '{tag}' on '{repo}' ({detail})."
            )
        if not create_resp.ok:
            detail = create_resp.safe_error_summary(secrets)
            raise PublishError(
                f"Failed to create remote tag '{tag}' on '{repo}' ({detail})."
            )
        payload = self._json_dict(create_resp, f"created tag '{tag}'")
        target = payload.get("target")
        created_sha = str(target.get("hash") or "") if isinstance(target, dict) else ""
        return created_sha or commit_sha

    def _resolve_main_branch_commit(
        self,
        *,
        client: _HttpClient,
        headers: dict[str, str],
        auth: tuple[str, str] | None,
        secrets: tuple[str, ...],
        repo: str,
    ) -> str:
        """Resolve the HEAD commit SHA of the repository's main branch."""
        if not self._main_branch:
            self.preflight()
        branch = self._main_branch or "main"
        resp = self._request(
            client,
            "GET",
            f"{BITBUCKET_API_BASE}/repositories/{repo}/refs/branches/{quote(branch, safe='')}",
            headers=headers,
            auth=auth,
            context=f"resolving branch '{branch}'",
        )
        if not resp.ok:
            detail = resp.safe_error_summary(secrets)
            raise PublishError(
                f"Cannot resolve default branch '{branch}' on '{repo}' ({detail}). "
                "Pass `--expected-commit <sha>` when using `--create-tag`."
            )
        payload = self._json_dict(resp, f"branch '{branch}'")
        target = payload.get("target")
        sha = str(target.get("hash") or "") if isinstance(target, dict) else ""
        if not sha:
            raise PublishError(
                f"Bitbucket branch '{branch}' on '{repo}' did not return a commit hash."
            )
        return sha

    def _upload_binary(
        self,
        *,
        client: _HttpClient,
        headers: dict[str, str],
        auth: tuple[str, str] | None,
        secrets: tuple[str, ...],
        repo: str,
        downloads_url: str,
        manifest_name: str,
        asset: Path,
    ) -> None:
        """Stream one binary asset via multipart POST to Bitbucket Downloads."""
        try:
            response = client.upload_multipart_file(
                downloads_url,
                asset,
                field_name="files",
                headers=headers,
                auth=auth,
            )
        except HttpRequestError as exc:
            raise PublishError(
                f"Failed to upload '{asset.name}' to Bitbucket Downloads on "
                f"'{repo}': {exc}. Manifest '{manifest_name}' was not uploaded; "
                "re-run with `--resume` to continue."
            ) from exc

        if response.status_code in (401, 403):
            detail = response.safe_error_summary(secrets)
            raise PublishAuthError(
                f"Bitbucket refused uploading '{asset.name}' to '{repo}' ({detail})."
            )
        if not response.ok:
            detail = response.safe_error_summary(secrets)
            raise PublishError(
                f"Failed to upload '{asset.name}' to Bitbucket Downloads on "
                f"'{repo}' ({detail}). Manifest '{manifest_name}' was not uploaded; "
                "re-run with `--resume` to continue."
            )

    def _upload_json_blob(
        self,
        *,
        client: _HttpClient,
        headers: dict[str, str],
        auth: tuple[str, str] | None,
        secrets: tuple[str, ...],
        repo: str,
        downloads_url: str,
        filename: str,
        payload: dict[str, Any],
    ) -> None:
        """Upload a JSON manifest file via multipart POST to Bitbucket Downloads."""
        raw = (json.dumps(payload, indent=2) + "\n").encode()
        body = MultipartFileBody(
            io.BytesIO(raw),
            len(raw),
            filename,
            field_name="files",
            content_type="application/json",
        )
        req_headers = dict(headers)
        req_headers["Content-Type"] = body.content_type
        req_headers["Content-Length"] = str(len(body))
        try:
            response = client.request(
                "POST",
                downloads_url,
                headers=req_headers,
                data=body,
                auth=auth,
                timeout=UPLOAD_TIMEOUT,
                retry=False,
            )
        except HttpRequestError as exc:
            raise PublishError(
                f"Failed to upload manifest '{filename}' to '{repo}': {exc}."
            ) from exc

        if not response.ok:
            detail = response.safe_error_summary(secrets)
            raise PublishError(
                f"Failed to upload manifest '{filename}' to '{repo}' ({detail})."
            )

    def _fetch_existing_latest_version(
        self,
        *,
        client: _HttpClient,
        headers: dict[str, str],
        auth: tuple[str, str] | None,
        repo: str,
    ) -> str | None:
        """Read ``version`` from existing ``latest.json`` without leaking credentials on 302."""
        response = self._request(
            client,
            "GET",
            f"{BITBUCKET_API_BASE}/repositories/{repo}/downloads/{LATEST_MANIFEST_NAME}",
            headers=headers,
            auth=auth,
            allow_redirect_status=True,
            context="reading existing latest.json",
        )

        target_response = response
        if 300 <= response.status_code < 400:
            location = response.header("Location").strip()
            parsed = urlparse(location)
            if parsed.scheme.lower() != "https" or not parsed.hostname:
                return None
            redirect_host = (
                f"{parsed.hostname.lower()}:{parsed.port}"
                if parsed.port
                else parsed.hostname.lower()
            )
            # Credentials are NEVER sent to the S3 redirect target.
            unauth_client = HttpClientFactory.create_client(
                allowed_hosts=(redirect_host,),
                secrets=(),
                session=self._config.get("redirect_session"),
            )
            try:
                target_response = unauth_client.request(
                    "GET",
                    location,
                    headers={"Accept": "application/json"},
                )
            except HttpRequestError:
                return None

        if not target_response.ok:
            return None
        try:
            doc = target_response.json()
        except HttpRequestError:
            return None
        if isinstance(doc, dict) and isinstance(doc.get("version"), str):
            return doc["version"].strip() or None
        return None

    @staticmethod
    def _build_version_manifest(
        *,
        repo: str,
        project_name: str,
        version: str,
        tag: str,
        commit: str,
        title: str,
        notes: str | None,
        prerelease: bool,
        draft: bool,
        published_at: str,
        assets: list[Path],
    ) -> dict[str, Any]:
        """Construct the versioned Bitbucket release manifest dictionary."""
        asset_entries = [
            {
                "name": asset.name,
                "size": asset.stat().st_size,
                "sha256": _sha256_file(asset),
                "download_url": (
                    f"https://{BITBUCKET_WEB_HOST}/{repo}/downloads/"
                    f"{quote(asset.name, safe='')}"
                ),
            }
            for asset in assets
        ]
        return {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "project": project_name,
            "version": version,
            "tag": tag,
            "commit": commit,
            "title": title,
            "notes": notes or "",
            "prerelease": prerelease,
            "draft": draft,
            "published_at": published_at,
            "assets": asset_entries,
        }

    @staticmethod
    def _json_dict(response: HttpResponse, context: str) -> dict[str, Any]:
        """Decode a JSON object response or raise ``PublishError``."""
        try:
            data = response.json()
        except HttpRequestError as exc:
            raise PublishError(
                f"Invalid Bitbucket JSON response for {context}."
            ) from exc
        if not isinstance(data, dict):
            raise PublishError(f"Unexpected Bitbucket response format for {context}.")
        return data
