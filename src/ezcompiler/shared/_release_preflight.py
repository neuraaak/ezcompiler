# ///////////////////////////////////////////////////////////////
# _RELEASE_PREFLIGHT - Pre-publication recap of a release
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Value object describing a release before it is published.

``PublishService.preflight_release()`` runs every pre-publication check
(credentials, repository access, release conflict, remote tag/commit state,
and staged artifacts with SHA-256 digests) and returns this recap. The
interfaces layer only displays it and asks for confirmation: it never holds
a ``PublisherPort`` nor decides the publisher/uploader routing.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
from dataclasses import dataclass, field
from pathlib import Path

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


@dataclass(frozen=True)
class ReleasePreflight:
    """What a release publication would do, once every check has passed.

    Attributes:
        destination: Resolved release destination (``github``, ``disk``, …).
        is_platform: True when the destination is a release platform, so the
            publication is irreversible and must be confirmed.
        publisher_name: Human-readable publisher name, platform path only.
        repo: Target repository path (``owner/repo`` or GitLab group path).
        assets: Artifacts that would be attached, platform path only.
        host: Target platform hostname (e.g. ``github.com``, ``gitgud.io``).
        tag_exists: Whether the remote Git tag already exists.
        tag_commit: Full commit SHA of the existing remote tag, if present.
        will_create_tag: True when ``--create-tag`` was requested and the tag
            will be created remotely during publication.
        target_commit: Commit SHA that a newly created tag will point to, if
            specified explicitly.
        asset_digests: Mapping from asset filename to hex SHA-256 digest
            computed during preflight (re-checked before upload for anti-TOCTOU).
    """

    destination: str
    is_platform: bool
    publisher_name: str | None = None
    repo: str | None = None
    assets: tuple[Path, ...] = field(default_factory=tuple)
    host: str | None = None
    tag_exists: bool = False
    tag_commit: str | None = None
    will_create_tag: bool = False
    target_commit: str | None = None
    asset_digests: dict[str, str] = field(default_factory=dict)
