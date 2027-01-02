# ///////////////////////////////////////////////////////////////
# PUBLISH_SERVICE - Publication orchestration (update tree & release)
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Publish service - Orchestrates the two publication paths.

``publish_update`` transfers the signed TUF tree; ``publish_release``
either creates a platform release (github) or copies the assets to a file
destination (disk/server/r2). This module owns the routing between the two
and is the only place that decides it.

The human-facing confirmation lives in ``interfaces/``, never here: a
service must not read stdin.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import logging
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

# Local imports
from .._types import AuthProvider, PublisherPort
from ..adapters import PublisherFactory
from ..shared import ReleasePreflight
from ..shared._compiler_config import _GITLAB_PROJECT_PATH_RE, _OWNER_REPO_RE
from ..shared.exceptions import (
    AuthError,
    PublishConflictError,
    PublishError,
    PublishTagMismatchError,
    UploadError,
)
from ..utils import infer_repo_from_git
from .auth_service import AuthService
from .pipeline_service import PipelineService
from .tuf_service import TufService
from .uploader_service import UploaderService

if TYPE_CHECKING:
    from ..shared import CompilerConfig

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

_PLATFORMS: tuple[str, ...] = ("github", "gitlab", "bitbucket")
_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")

logger = logging.getLogger(__name__)

# ///////////////////////////////////////////////////////////////
# HELPERS
# ///////////////////////////////////////////////////////////////


def _normalize_commit_sha(commit: str) -> str:
    """Validate and lowercase a commit SHA (7-40 hex chars)."""
    cleaned = commit.strip()
    if not _COMMIT_SHA_RE.fullmatch(cleaned):
        raise PublishTagMismatchError(
            f"Invalid expected commit SHA '{commit}'. "
            "Provide 7 to 40 hexadecimal characters."
        )
    return cleaned.lower()


def _commits_match(remote_sha: str, expected_sha: str) -> bool:
    """Return True when ``remote_sha`` matches ``expected_sha`` (full or prefix)."""
    remote = remote_sha.strip().lower()
    expected = expected_sha.strip().lower()
    return remote == expected or remote.startswith(expected)


# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class PublishService:
    """Orchestrates TUF-tree and release publication."""

    # ////////////////////////////////////////////////
    # ROUTING
    # ////////////////////////////////////////////////

    @staticmethod
    def resolve_publisher(
        config: CompilerConfig,
        release_destination: str | None = None,
        *,
        auth_service: AuthService | None = None,
        hostname: str | None = None,
        account: str | None = None,
        no_keyring: bool = False,
    ) -> PublisherPort | None:
        """Return a publisher for platform destinations, else ``None``.

        Args:
            config: Current configuration.
            release_destination: Override for ``config.release_destination``.
            auth_service: Optional ``AuthService`` override (testing seam).
            hostname: Optional self-hosted hostname override (GitLab only).
            account: Optional keyring account label.
            no_keyring: Disable OS keyring lookup (environment variables only).

        Returns:
            PublisherPort | None: ``None`` when the destination is a file
                backend (disk/server/r2) and the uploader path applies.

        Raises:
            PublisherTypeError: If the platform is not supported.
            PublishError: If ``release_endpoint`` or ``hostname`` is invalid.
        """
        dest = (release_destination or config.release_destination).lower()
        if dest not in _PLATFORMS:
            return None

        endpoint = config.release_endpoint.strip()
        if dest == "gitlab":
            if endpoint:
                segments = endpoint.split("/")
                if not _GITLAB_PROJECT_PATH_RE.fullmatch(endpoint) or any(
                    seg in (".", "..") for seg in segments
                ):
                    raise PublishError(
                        f"release_endpoint '{endpoint}' is not a valid GitLab "
                        "project path ('namespace/project' or 'group/subgroup/project')."
                    )
            raw_host = (
                (hostname or "").strip()
                or os.environ.get("GITLAB_URL", "").strip()
                or config.release_host.strip()
                or None
            )
            try:
                host = AuthService.normalize_host("gitlab", raw_host)
            except AuthError as exc:
                raise PublishError(str(exc)) from exc
            if not endpoint:
                inferred = infer_repo_from_git(host)
                if inferred and _GITLAB_PROJECT_PATH_RE.fullmatch(inferred):
                    endpoint = inferred
        else:
            if hostname and hostname.strip():
                raise PublishError(
                    f"--hostname is not supported for '{dest}' releases."
                )
            # The config only validates the owner/repo form when
            # release_destination already names a platform: an override
            # (-rld github/bitbucket) on a disk/r2 config would bring a path
            # or a bucket through as repo.
            if endpoint and not _OWNER_REPO_RE.fullmatch(endpoint):
                raise PublishError(
                    f"release_endpoint '{endpoint}' is not an 'owner/repo' "
                    f"repository usable for '{dest}' publication."
                )
            host = "bitbucket.org" if dest == "bitbucket" else "github.com"
            if not endpoint:
                inferred = infer_repo_from_git(host)
                if inferred and _OWNER_REPO_RE.fullmatch(inferred):
                    endpoint = inferred

        pub_config: dict[str, Any] = {
            "host": host,
            "project_name": config.project_name,
            "version": config.version,
        }
        if endpoint:
            pub_config["repo"] = endpoint

        if dest in PublisherFactory.get_supported_types() and dest in (
            "github",
            "gitlab",
            "bitbucket",
        ):
            provider: AuthProvider = dest  # type: ignore[assignment]
            svc = auth_service or AuthService()
            try:
                creds = svc.resolve_credentials(
                    provider,
                    host=host,
                    account=account,
                    allow_keyring=not no_keyring,
                )
                pub_config["credentials"] = creds
            except AuthError as exc:
                # Defer raising until preflight()/exists()/publish() so
                # resolve_publisher() stays a pure routing/factory boundary.
                pub_config["auth_error"] = str(exc)

        return PublisherFactory.create_publisher(dest, pub_config)

    @staticmethod
    def preflight_release(
        config: CompilerConfig,
        *,
        tag: str,
        release_destination: str | None = None,
        create_tag: bool = False,
        expected_commit: str | None = None,
        hostname: str | None = None,
        account: str | None = None,
        no_keyring: bool = False,
        auth_service: AuthService | None = None,
    ) -> ReleasePreflight:
        """Run every pre-publication check and return the recap to display.

        The routing decision and the ``PublisherPort`` lifecycle both stay
        here: the interfaces layer receives a value object, shows it and asks
        for confirmation. Every check runs before that confirmation, so once
        the operator says yes only a network failure remains.

        Args:
            config: Current configuration.
            tag: Release tag to publish (platform path only).
            release_destination: Override for ``config.release_destination``.
            create_tag: Allow creating ``tag`` remotely if it does not exist.
            expected_commit: Optional commit SHA that must match the remote tag
                (or exist remotely when creating a new tag).
            hostname: Optional self-hosted hostname override (GitLab only).
            account: Optional keyring account label.
            no_keyring: Disable OS keyring lookup (environment variables only).
            auth_service: Optional ``AuthService`` override (testing seam).

        Returns:
            ReleasePreflight: Recap of what the publication would do.

        Raises:
            PublishAuthError: If credentials are missing or rejected.
            PublishConflictError: If a published release already exists for ``tag``.
            PublishTagMismatchError: If the remote tag is absent (without
                ``create_tag=True``), points to a different commit than
                ``expected_commit``, or ``expected_commit`` is not pushed.
            PublishError: On other platform validation or network errors.
            PublisherTypeError: If the platform is not supported.
            ReleaseError: If an enabled installer is missing, or nothing was
                built.
        """
        dest = (release_destination or config.release_destination).lower()
        publisher = PublishService.resolve_publisher(
            config,
            release_destination,
            auth_service=auth_service,
            hostname=hostname,
            account=account,
            no_keyring=no_keyring,
        )
        if publisher is None:
            return ReleasePreflight(destination=dest, is_platform=False)

        normalized_expected = (
            _normalize_commit_sha(expected_commit)
            if expected_commit is not None
            else None
        )

        publisher.preflight()
        if publisher.exists(tag):
            raise PublishConflictError(
                f"Release {tag} already exists. Delete it or change version."
            )

        resolved_repo = _extract_publisher_str(publisher, "repo") or (
            config.release_endpoint.strip() or None
        )
        resolved_host = _extract_publisher_str(publisher, "host")
        target_label = resolved_repo or dest

        tag_commit = publisher.get_tag_commit(tag)
        will_create_tag = False
        target_commit: str | None = None

        if tag_commit is not None:
            if normalized_expected is not None and not _commits_match(
                tag_commit, normalized_expected
            ):
                raise PublishTagMismatchError(
                    f"Remote tag '{tag}' on '{target_label}' points to commit "
                    f"{tag_commit}, which does not match expected commit "
                    f"{normalized_expected}. Never move an existing tag; "
                    "reconcile the tag or version first."
                )
        else:
            if not create_tag:
                raise PublishTagMismatchError(
                    f"Remote tag '{tag}' does not exist on '{target_label}'. "
                    f"Create and push the tag first (`git tag {tag} && "
                    f"git push origin {tag}`), or pass `--create-tag` to let "
                    "the platform create it remotely."
                )
            if normalized_expected is not None:
                if not publisher.commit_exists(normalized_expected):
                    raise PublishTagMismatchError(
                        f"Expected commit '{normalized_expected}' does not exist "
                        f"on '{target_label}'. Push your commits before using "
                        "`--create-tag`."
                    )
                target_commit = normalized_expected
            will_create_tag = True

        assets = PipelineService.stage_versioned_assets(config)
        digests = PipelineService.compute_asset_digests(assets)
        return ReleasePreflight(
            destination=dest,
            is_platform=True,
            publisher_name=publisher.get_publisher_name(),
            repo=resolved_repo,
            assets=tuple(assets),
            host=resolved_host,
            tag_exists=tag_commit is not None,
            tag_commit=tag_commit,
            will_create_tag=will_create_tag,
            target_commit=target_commit,
            asset_digests=digests,
        )

    # ////////////////////////////////////////////////
    # PUBLICATION
    # ////////////////////////////////////////////////

    @staticmethod
    def publish_update(
        config: CompilerConfig,
        *,
        destination: str | None = None,
        repo_destination: str | None = None,
        upload_config: dict[str, Any] | None = None,
        allow_stale: bool = False,
    ) -> None:
        """Transfer the signed TUF tree to the update backend.

        Never routed to a platform release: a TUF tree must be served over
        HTTP on stable paths, which release assets do not provide.

        Args:
            config: Current configuration.
            destination: Override for the resolved repo destination.
            repo_destination: Override for ``config.repo_destination``.
            upload_config: Extra options forwarded to the uploader.
            allow_stale: Publish even when the tree does not hold
                ``config.version``, to re-publish an earlier release.

        Raises:
            ReleaseError: If ``config.version`` is not signed in the tree and
                ``allow_stale`` is False.
            UploadError: If the transfer fails.
        """
        if not allow_stale:
            TufService.ensure_version_in_tree(config)
        repo_dir = TufService.repo_dir(config)
        repo_dest = repo_destination or config.repo_destination
        logger.info("Publishing TUF update tree (%s)", repo_dest)
        UploaderService.upload_tuf_repo(
            config, repo_dir, repo_dest, destination, upload_config
        )

    @staticmethod
    def publish_release(
        config: CompilerConfig,
        assets: list[Path],
        *,
        tag: str,
        title: str,
        notes: str | None = None,
        prerelease: bool = False,
        draft: bool = False,
        destination: str | None = None,
        release_destination: str | None = None,
        upload_config: dict[str, Any] | None = None,
        expected_digests: Mapping[str, str] | None = None,
        target_commit: str | None = None,
        resume: bool = False,
        hostname: str | None = None,
        account: str | None = None,
        no_keyring: bool = False,
        auth_service: AuthService | None = None,
    ) -> str | None:
        """Publish the release assets.

        Args:
            config: Current configuration.
            assets: Files to attach (platform path only). The file path
                re-assembles ``release/`` exactly as before and ignores it.
            tag: Release tag (platform path only).
            title: Release title (platform path only).
            notes: Release body; ``None`` requests generated notes.
            prerelease: Mark as pre-release.
            draft: Create unpublished.
            destination: Override for the resolved release destination.
            release_destination: Override for ``config.release_destination``.
            upload_config: Extra options forwarded to the uploader.
            expected_digests: Optional mapping of asset name -> hex SHA-256
                from preflight, re-verified immediately before upload
                (anti-TOCTOU).
            target_commit: Optional commit SHA when creating a new tag.
            resume: Resume an incomplete draft release instead of failing.
            hostname: Optional self-hosted hostname override (GitLab only).
            account: Optional keyring account label.
            no_keyring: Disable OS keyring lookup (environment variables only).
            auth_service: Optional ``AuthService`` override (testing seam).

        Returns:
            str | None: The release URL on the platform path, ``None`` on the
                file-destination path.

        Raises:
            PublishError: If platform publication fails.
            ReleaseError: If anti-TOCTOU digest verification fails.
            UploadError: If the file transfer fails, or nothing was built.
        """
        # Routing resolved here and nowhere else: the CLI never handles a
        # PublisherPort (it goes through preflight_release()).
        publisher = PublishService.resolve_publisher(
            config,
            release_destination,
            auth_service=auth_service,
            hostname=hostname,
            account=account,
            no_keyring=no_keyring,
        )
        if publisher is None:
            # File path: delegated as is to the existing code, which puts
            # the artifacts under <dest>/release/ and handles the r2/server
            # variants. Do NOT reimplement the upload loop here: the
            # `release/` subdirectory and the destination branches would be
            # lost.
            rel_dest = release_destination or config.release_destination
            logger.info("Uploading release assets (%s)", rel_dest)
            release_root = PipelineService.assemble_release_dir(config)
            # assemble_release_dir only copies what exists: without a
            # build, an empty directory would be transferred as a success.
            if not any(release_root.iterdir()):
                raise UploadError(
                    f"No artifact to publish in {release_root} "
                    "(zip or installer): run the compilation first."
                )
            UploaderService.upload_release_zip(
                config, release_root, rel_dest, destination, upload_config
            )
            return None

        if not assets:
            raise PublishError(f"No asset to publish for {tag}.")

        if expected_digests is not None:
            PipelineService.verify_asset_digests(assets, expected_digests)

        logger.info("Publishing release %s via %s", tag, publisher.get_publisher_name())
        url = publisher.publish(
            assets,
            tag=tag,
            title=title,
            notes=notes,
            prerelease=prerelease,
            draft=draft,
            target_commit=target_commit,
            resume=resume,
        )
        if not url:
            raise PublishError(
                f"Publishing {tag} returned no URL — cannot confirm that it succeeded."
            )
        return url


def _extract_publisher_str(publisher: PublisherPort, key: str) -> str | None:
    """Safely read an optional string config field from a ``PublisherPort``."""
    cfg = getattr(publisher, "config", None)
    if isinstance(cfg, Mapping):
        val = cfg.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None
