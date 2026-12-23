# ///////////////////////////////////////////////////////////////
# BASE_RELEASER - Abstract base releaser interface
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Base releaser - Abstract base class for secure-release packagers.

Defines the interface (conforming to ``types.ReleaserPort``) and shared
validation for releasers. The structural contract is the Port; this base
factors common behaviour. Boundaries are typed via the Port, not this base.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from ..shared.exceptions import BundleBuildError

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


# The structural contract (Port) is defined by ``types.ReleaserPort`` (Protocol).
# This class stays a concrete abstract base: it conforms to the Port and
# factors out the shared behavior (bundle_dir validation).
# The boundaries (factory, service) are typed through the Port, not this base.
class BaseReleaser(ABC):
    """Abstract base class for secure-release packagers."""

    # ////////////////////////////////////////////////
    # INITIALIZATION
    # ////////////////////////////////////////////////

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self._config = config or {}

    # ////////////////////////////////////////////////
    # ABSTRACT METHODS
    # ////////////////////////////////////////////////

    @abstractmethod
    def release(
        self,
        bundle_dir: Path,
        app_name: str,
        version: str,
        repo_dir: Path,
        *,
        patch: bool = True,
        required: bool = False,
    ) -> Path:
        """Build and sign the local TUF repository. Raises ReleaseError."""

    @abstractmethod
    def init_keys(self, app_name: str, repo_dir: Path, keys_dir: Path) -> bool:
        """Initialize TUF keys and the repo skeleton. Idempotent.

        Returns True if the init ran, False if it was already present (skip).
        Raises ReleaseError / SigningKeyError on failure.
        """

    @abstractmethod
    def refresh_expiration(
        self,
        app_name: str,
        repo_dir: Path,
        keys_dir: Path,
        *,
        roles: tuple[str, ...] = ("targets", "snapshot", "timestamp"),
        days: int | None = None,
    ) -> Path:
        """Re-sign metadata to push out expiration without a new release.

        Returns the local repository directory.
        Raises ReleaseError / SigningKeyError on failure.
        """

    @abstractmethod
    def remove_latest(self, app_name: str, repo_dir: Path, keys_dir: Path) -> str:
        """Remove the latest archive and its patch, re-sign, return the version.

        Raises ReleaseError / SigningKeyError on failure.
        """

    @abstractmethod
    def get_releaser_name(self) -> str:
        """Human-readable releaser name."""

    def migrate_keys(self, source_dir: Path, target_dir: Path) -> list[Path]:  # noqa: ARG002
        """Convert key files from an older format, once.

        A backend without a legacy key format has nothing to convert:
        it returns an empty list. Raises SigningKeyError on failure.
        """
        return []

    def migrate_config(self, keys_dir: Path) -> Path | None:  # noqa: ARG002
        """Convert the repository config from an older format, once.

        A backend without a legacy config has nothing to convert: it returns
        None. Raises ReleaseError on failure.
        """
        return None

    # ////////////////////////////////////////////////
    # VALIDATION METHODS
    # ////////////////////////////////////////////////

    def _validate_bundle_dir(self, bundle_dir: Path) -> None:
        """Ensure the bundle directory exists and is non-empty."""
        if not bundle_dir.is_dir():
            raise BundleBuildError(f"Bundle directory does not exist: {bundle_dir}")
        if not any(bundle_dir.iterdir()):
            raise BundleBuildError(f"Bundle directory is empty: {bundle_dir}")
