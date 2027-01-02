# ///////////////////////////////////////////////////////////////
# TYPES - Type Aliases Module
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Type aliases module for ezcompiler.

This module centralizes common type aliases used throughout the library
to improve code readability, maintainability, and type safety.

Example:
    >>> from ezcompiler._types import IncludeFiles, CompilerName
    >>>
    >>> def build(compiler: CompilerName, files: IncludeFiles) -> None:
    ...     pass
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

if TYPE_CHECKING:
    from .shared import BackendHealth, CompilerConfig

# ///////////////////////////////////////////////////////////////
# TYPE ALIASES
# ///////////////////////////////////////////////////////////////

# ------------------------------------------------
# Path Types
# ------------------------------------------------

type FilePath = str | Path
"""Type alias for file path inputs.

Accepts:
    - str: String file path
    - Path: pathlib.Path object

Used by: CompilerConfig, template loaders, file utilities.
"""

# ------------------------------------------------
# Compiler Types
# ------------------------------------------------

type CompilerName = str
"""Type alias for compiler name selection.

Valid values: "" (unset -> prompt), "Cx_Freeze", "PyInstaller", "Nuitka"

Used by: CompilerConfig.compiler, EzCompiler.compile_project().
"""

type RepoDestination = Literal["disk", "server", "r2"]
"""Type alias for the TUF repository upload backend.

Valid values: "disk", "server", "r2"

Used by: CompilerConfig.repo_destination, `ezcompiler publish update`.
"""

type ReleaseDestination = Literal[
    "disk", "server", "r2", "github", "gitlab", "bitbucket"
]
"""Type alias for the release asset destination or publication platform.

Valid values: "disk", "server", "r2", "github", "gitlab", "bitbucket"

Used by: CompilerConfig.release_destination, `ezcompiler publish release`.
"""

type ReleaseTarget = Literal["eztuf", "tufup"]
"""Type alias for the secure-release backend selection.

Valid values: "eztuf", "tufup" (deprecated alias of "eztuf", removed in 6.0)

Used by: CompilerConfig.release_type, ReleaserFactory.
"""

type AuthProvider = Literal["github", "gitlab", "bitbucket", "r2", "server"]
"""Type alias for authentication providers managed by AuthService.

Valid values: "github", "gitlab", "bitbucket", "r2", "server"

Used by: AuthService, CredentialScope, `ezcompiler auth`.
"""

type CredentialSource = Literal["env", "keyring"]
"""Type alias for where a resolved credential was loaded from.

Valid values: "env", "keyring"

Used by: ResolvedCredentials, AuthService.
"""

# ------------------------------------------------
# Configuration Types
# ------------------------------------------------

type IncludeFiles = dict[str, list[str]]
"""Type alias for the include_files configuration structure.

Expected shape::

    {
        "files": ["path/to/file1.txt", "path/to/file2.dll"],
        "folders": ["path/to/assets/", "path/to/data/"],
    }

Used by: CompilerConfig.include_files.
"""

type JsonMap = dict[str, object]
"""Type alias for a generic JSON-serializable mapping.

Used by: configuration parsers, template renderers, YAML/JSON loaders.
"""

# ///////////////////////////////////////////////////////////////
# PORTS (structural contracts — Hexagonal architecture)
# ///////////////////////////////////////////////////////////////


@runtime_checkable
class CompilerPort(Protocol):
    """Structural contract for a project compiler (Port).

    Any object exposing this surface is a valid compiler — no inheritance
    required. ``adapters.BaseCompiler`` and its subclasses conform to it.

    Used by: CompilerFactory return type, CompilationResult.compiler_instance.
    """

    @property
    def config(self) -> CompilerConfig:
        """Configuration the compiler was built with."""
        ...

    @property
    def zip_needed(self) -> bool:
        """Whether the compiled output must be zipped."""
        ...

    def compile(self, console: bool = True) -> None:
        """Compile the project. Raises CompilationError on failure."""
        ...

    def get_compiler_name(self) -> str:
        """Human-readable compiler name."""
        ...


@runtime_checkable
class UploaderPort(Protocol):
    """Structural contract for an artifact uploader (Port).

    Any object exposing this surface is a valid uploader — no inheritance
    required. ``adapters.BaseUploader`` and its subclasses conform to it.

    Used by: UploaderFactory return type, UploaderService boundaries.
    """

    def upload(self, source_path: Path, destination: str) -> None:
        """Upload a file or directory. Raises UploadError on failure."""
        ...

    def download(self, remote_source: str, local_dir: Path) -> None:
        """Download a remote tree into ``local_dir``. Raises UploadError."""
        ...

    def get_uploader_name(self) -> str:
        """Human-readable uploader name."""
        ...


@runtime_checkable
class ReleaserPort(Protocol):
    """Structural contract for a secure-release packager (Port).

    Any object exposing this surface is a valid releaser — no inheritance
    required. ``adapters.BaseReleaser`` and its subclasses conform to it.

    Used by: ReleaserFactory return type, ReleaseService boundaries.
    """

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
        """Build and sign the local TUF repository for ``bundle_dir``.

        ``required`` marks the version as mandatory for clients (eztuf ``required``).

        Returns the path to the produced ``repository/`` tree.
        Raises ReleaseError on failure.
        """
        ...

    def init_keys(self, app_name: str, repo_dir: Path, keys_dir: Path) -> bool:
        """Initialize TUF keys and the repo skeleton. Idempotent.

        Returns True if the init ran, False if the keys were already present (skip).
        Raises ReleaseError / SigningKeyError on failure.
        """
        ...

    def refresh_expiration(
        self,
        app_name: str,
        repo_dir: Path,
        keys_dir: Path,
        *,
        roles: tuple[str, ...] = ...,
        days: int | None = None,
    ) -> Path:
        """Re-sign metadata to push out expiration without a new release.

        Returns the local repository directory.
        Raises ReleaseError / SigningKeyError on failure.
        """
        ...

    def remove_latest(self, app_name: str, repo_dir: Path, keys_dir: Path) -> str:
        """Remove the latest archive (and its patch), then re-sign.

        Returns the removed version as spelled in the archive name.
        Raises ReleaseError / SigningKeyError on failure.
        """
        ...

    def migrate_keys(self, source_dir: Path, target_dir: Path) -> list[Path]:
        """Convert key files written by an older backend, once.

        Returns the converted key files.
        Raises SigningKeyError on failure.
        """
        ...

    def migrate_config(self, keys_dir: Path) -> Path | None:
        """Convert the repository config written by an older backend, once.

        Returns the backup of the original file, None if nothing to convert.
        Raises ReleaseError on failure.
        """
        ...

    def get_releaser_name(self) -> str:
        """Human-readable releaser name."""
        ...


@runtime_checkable
class PublisherPort(Protocol):
    """Structural contract for an addressable release publisher (Port)."""

    def preflight(self) -> None:
        """Raise unless credentials and target repository access are valid."""
        ...

    def exists(self, tag: str) -> bool:
        """Whether a published release already exists for ``tag``."""
        ...

    def get_tag_commit(self, tag: str) -> str | None:
        """Return the commit SHA pointed to by remote ``tag``, or ``None`` if absent."""
        ...

    def commit_exists(self, commit: str) -> bool:
        """Return True when ``commit`` exists on the remote repository."""
        ...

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
        ...

    def get_publisher_name(self) -> str:
        """Human-readable publisher name."""
        ...


@runtime_checkable
class InstallerPort(Protocol):
    """Structural contract for a first-deployment installer builder (Port).

    Any object exposing this surface is a valid installer builder — no
    inheritance required. ``adapters.BaseInstaller`` and its subclasses
    conform to it.

    An implementation is constructed with an ``InstallerConfig`` (see
    ``adapters.BaseInstaller.__init__``); the config is not part of this
    structural contract since only ``build``/``get_installer_name`` are
    called through the Port.

    Used by: InstallerFactory return type, InstallerService boundaries.
    """

    def build(
        self,
        bundle_dir: Path,
        app_name: str,
        version: str,
        output_dir: Path,
        *,
        company_name: str = "",
        icon: str = "",
        main_file: str = "",
        main_exe: str = "",
        shortcuts: Sequence[tuple[str, str]] = (),
        path_task: bool = False,
    ) -> Path:
        """Build the installer executable. Raises InstallerError on failure."""
        ...

    def get_installer_name(self) -> str:
        """Human-readable installer backend name."""
        ...


@runtime_checkable
class CredentialStorePort(Protocol):
    """Structural contract for a secure OS credential store (Port).

    Any object exposing this surface is a valid credential store — no
    inheritance required. ``adapters._KeyringStore`` conforms to it.

    Used by: CredentialStoreFactory return type, AuthService boundaries.
    """

    def check_backend(self) -> BackendHealth:
        """Inspect and validate the active credential store backend."""
        ...

    def get_secret(self, service: str, account: str) -> str | None:
        """Read a secret for ``(service, account)``, or ``None`` if absent."""
        ...

    def set_secret(self, service: str, account: str, secret: str) -> None:
        """Persist ``secret`` for ``(service, account)`` in the OS vault."""
        ...

    def delete_secret(self, service: str, account: str) -> bool:
        """Delete ``(service, account)``. Returns True if an entry was removed."""
        ...

    def get_store_name(self) -> str:
        """Human-readable credential store backend name."""
        ...


# ///////////////////////////////////////////////////////////////
# PUBLIC API
# ///////////////////////////////////////////////////////////////

__all__ = [
    "FilePath",
    "CompilerName",
    "RepoDestination",
    "ReleaseDestination",
    "ReleaseTarget",
    "AuthProvider",
    "CredentialSource",
    "IncludeFiles",
    "JsonMap",
    "CompilerPort",
    "UploaderPort",
    "ReleaserPort",
    "PublisherPort",
    "InstallerPort",
    "CredentialStorePort",
]
