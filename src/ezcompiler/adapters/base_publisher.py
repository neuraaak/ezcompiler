# ///////////////////////////////////////////////////////////////
# BASE_PUBLISHER - Abstract base REST release publisher
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Shared validation and credential helpers for REST release publishers.

Concrete publishers communicate directly with platform REST APIs over
``_HttpClient``; no external CLI subprocesses (``gh``/``glab``) are used.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

# Local imports
from ..shared import ResolvedCredentials
from ..shared.exceptions import PublishAuthError, PublishError

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class BasePublisher(ABC):
    """Abstract base class for platform REST release publishers."""

    _provider_name: str = ""

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self._config: dict[str, Any] = dict(config) if config else {}

    @property
    def config(self) -> dict[str, Any]:
        """Publisher configuration."""
        return self._config

    @abstractmethod
    def preflight(self) -> None:
        """Raise unless credentials and target repository access are valid."""

    @abstractmethod
    def exists(self, tag: str) -> bool:
        """Whether a published release already exists for ``tag``."""

    @abstractmethod
    def get_tag_commit(self, tag: str) -> str | None:
        """Return the commit SHA pointed to by remote ``tag``, or ``None``."""

    @abstractmethod
    def commit_exists(self, commit: str) -> bool:
        """Return True when ``commit`` exists on the remote repository."""

    @abstractmethod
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
        """Create (or resume) a release with ``assets`` and return its URL."""

    @abstractmethod
    def get_publisher_name(self) -> str:
        """Human-readable publisher name."""

    # ////////////////////////////////////////////////
    # SHARED VALIDATION HELPERS
    # ////////////////////////////////////////////////

    def _require_credentials(self) -> ResolvedCredentials:
        """Return injected ``ResolvedCredentials`` or raise ``PublishAuthError``."""
        creds = self._config.get("credentials")
        if isinstance(creds, ResolvedCredentials):
            return creds
        auth_error = self._config.get("auth_error")
        if isinstance(auth_error, str) and auth_error.strip():
            raise PublishAuthError(auth_error.strip())
        provider = self._provider_name or "the platform"
        raise PublishAuthError(
            f"Missing authentication credentials for {provider}. "
            f"Run `ezcompiler auth login {provider}` or export the required "
            "environment variable."
        )

    def _require_repo(self) -> str:
        """Return the configured repository path or raise ``PublishError``."""
        repo = str(self._config.get("repo") or "").strip()
        if not repo:
            raise PublishError(
                "Missing target repository. Set `release_endpoint` in "
                "[tool.ezcompiler.upload] (for example, 'owner/repo')."
            )
        return repo

    @staticmethod
    def _validate_tag(tag: str) -> None:
        """Reject empty, whitespace-containing, or option-like release tags."""
        if not tag or tag.startswith("-") or any(ch.isspace() for ch in tag):
            raise PublishError(f"Invalid release tag: '{tag}'.")

    @staticmethod
    def _validate_commit(commit: str) -> str:
        """Validate a Git commit SHA (7 to 40 hex characters)."""
        cleaned = commit.strip()
        if not _COMMIT_SHA_RE.fullmatch(cleaned):
            raise PublishError(
                f"Invalid Git commit SHA: '{commit}'. Expected 7-40 hexadecimal characters."
            )
        return cleaned

    @staticmethod
    def _validate_assets(assets: list[Path]) -> None:
        """Ensure every asset exists as a regular file with a unique filename."""
        if not assets:
            raise PublishError("No asset to publish. Run `ezcompiler compile` first.")
        missing = [str(a) for a in assets if not a.is_file()]
        if missing:
            raise PublishError(
                f"Asset not found: {', '.join(missing)}. "
                "Run `ezcompiler compile` first."
            )
        seen: set[str] = set()
        duplicates: list[str] = []
        for asset in assets:
            if asset.name in seen:
                duplicates.append(asset.name)
            seen.add(asset.name)
        if duplicates:
            raise PublishError(
                f"Duplicate release asset filenames: {', '.join(sorted(set(duplicates)))}."
            )
