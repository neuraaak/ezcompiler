# ///////////////////////////////////////////////////////////////
# DISK_UPLOADER - Local disk uploader implementation
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Disk uploader - Local disk upload handler for EzCompiler.

This module provides functionality for uploading files and directories to
local disk locations, with support for backup creation, permission preservation,
and overwrite control.

Note: Protocols layer should not perform logging directly. Logging is handled
by the service layer that orchestrates upload operations.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import contextlib
import shutil
import stat
from pathlib import Path
from typing import Any

# Local imports
from ..shared.exceptions import UploadError
from ..utils import FileUtils, UploaderUtils
from .base_uploader import BaseUploader

# ///////////////////////////////////////////////////////////////
# FUNCTIONS
# ///////////////////////////////////////////////////////////////


def _merge_order(relative: Path) -> tuple[bool, bool, Path]:
    """Sort key copying TUF metadata last, and ``timestamp.json`` at the end.

    A client may read the folder during the copy: metadata must not announce
    an archive that is not there yet.
    """
    return (
        relative.parts[0] == "metadata",
        relative.name == "timestamp.json",
        relative,
    )


# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class DiskUploader(BaseUploader):
    """
    Uploader for local disk operations.

    Handles copying files and directories to local disk locations with
    configurable behavior for permissions, overwrites, and backups.

    Configuration keys:
        preserve_permissions (bool): Preserve file permissions (default: True)
        overwrite (bool): Allow overwriting existing files (default: True)
        create_backup (bool): Create backup before overwrite (default: False)
        mode (str): How a directory reaches an existing destination.
            "replace" deletes the destination first (default); "merge" copies
            file by file and deletes nothing.

    Example:
        >>> config = {"preserve_permissions": True, "overwrite": True}
        >>> uploader = DiskUploader(config)
        >>> uploader.upload(Path("source.zip"), "/path/to/destination.zip")
    """

    # ////////////////////////////////////////////////
    # INITIALIZATION
    # ////////////////////////////////////////////////

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        """
        Initialize the disk uploader.

        Args:
            config: Optional configuration dictionary with keys:
                - preserve_permissions (bool): Preserve file permissions
                - overwrite (bool): Allow overwriting existing files
                - create_backup (bool): Create backup before overwrite
                - mode (str): "replace" or "merge"
        """
        default_config = UploaderUtils.get_default_disk_config()
        UploaderUtils.reject_unknown_config_keys(
            config,
            # destination_path is injected by UploaderService.upload().
            (*default_config, "destination_path"),
            uploader="disk",
        )

        if config:
            default_config.update(config)

        super().__init__(default_config)

    # ////////////////////////////////////////////////
    # PUBLIC METHODS
    # ////////////////////////////////////////////////

    def get_uploader_name(self) -> str:
        """
        Get the name of this uploader.

        Returns:
            str: Name of the uploader
        """
        return "Disk Uploader"

    def upload(self, source_path: Path, destination: str) -> None:
        """
        Upload a file or directory to a local disk location.

        Args:
            source_path: Path to the source file or directory
            destination: Destination path on local disk

        Raises:
            UploadError: If upload fails

        Note:
            Creates parent directories automatically if they don't exist.
            A destination that is the source itself is already up to date:
            nothing is copied.
        """
        try:
            self._validate_source_path(source_path)
            dest_path = Path(destination)
            if source_path.is_dir() and self._is_already_in_place(
                source_path, dest_path
            ):
                return

            # For file uploads, treat destination as a directory and
            # preserve the source filename (e.g., "releases/Nuitka" + "build.zip"
            # -> "releases/Nuitka/build.zip")
            if source_path.is_file():
                FileUtils.create_directory_if_not_exists(dest_path)
                dest_path = dest_path / source_path.name
            else:
                FileUtils.create_directory_if_not_exists(dest_path)

            # Handle existing destination
            if not self._config["overwrite"] and dest_path.exists():
                if self._config["create_backup"]:
                    self._create_backup(dest_path)
                else:
                    raise UploadError(
                        f"Destination already exists and overwrite is disabled: {dest_path}"
                    )

            # Perform upload
            if source_path.is_file():
                self._upload_file(source_path, dest_path)
            else:
                self._upload_directory(source_path, dest_path)

        except UploadError:
            raise
        except Exception as e:
            raise UploadError(f"Disk upload failed: {e}") from e

    def download(self, remote_source: str, local_dir: Path) -> None:
        """
        Copy a remote disk tree into ``local_dir`` (recursive).

        Args:
            remote_source: Filesystem path of the remote tree.
            local_dir: Local directory to populate.

        Raises:
            UploadError: If the copy fails.

        Note:
            Missing remote source is a no-op (first run: empty channel).
        """
        try:
            source = Path(remote_source)
            if not source.exists():
                return
            local_dir.mkdir(parents=True, exist_ok=True)
            shutil.copytree(source, local_dir, dirs_exist_ok=True)
        except Exception as e:
            raise UploadError(f"Disk download failed: {e}") from e

    # ////////////////////////////////////////////////
    # PRIVATE METHODS
    # ////////////////////////////////////////////////

    @staticmethod
    def _is_already_in_place(source_path: Path, dest_path: Path) -> bool:
        """
        Tell whether a directory would be uploaded onto itself.

        Overwriting deletes the destination before the copy: applied to the
        source, or to a folder that contains it, it would destroy the files
        to upload.

        Raises:
            UploadError: If the destination contains the source
        """
        source, dest = source_path.resolve(), dest_path.resolve()
        if dest in source.parents:
            raise UploadError(
                f"Destination {dest_path} contains the folder to upload "
                f"({source_path}): choose another destination."
            )
        return source == dest

    def _upload_file(self, source_path: Path, dest_path: Path) -> None:
        """
        Upload a single file.

        Args:
            source_path: Source file path
            dest_path: Destination file path

        Note:
            Uses copy2 to preserve metadata, then optionally preserves permissions.
        """
        self._make_writable(dest_path)
        shutil.copy2(source_path, dest_path)

        # Preserve permissions if configured
        if self._config["preserve_permissions"]:
            with contextlib.suppress(OSError, AttributeError):
                shutil.copystat(source_path, dest_path)

    def _upload_directory(self, source_path: Path, dest_path: Path) -> None:
        """
        Upload a directory recursively.

        Args:
            source_path: Source directory path
            dest_path: Destination directory path

        Note:
            In "replace" mode, removes the destination if it exists and
            overwrite is enabled.
        """
        if self._config["mode"] == "merge":
            self._merge_directory(source_path, dest_path)
            return

        if dest_path.exists() and self._config["overwrite"]:
            shutil.rmtree(dest_path)

        shutil.copytree(
            source_path,
            dest_path,
            dirs_exist_ok=self._config["overwrite"],
            copy_function=(
                shutil.copy2 if self._config["preserve_permissions"] else shutil.copy
            ),
        )

    def _merge_directory(self, source_path: Path, dest_path: Path) -> None:
        """
        Copy a directory file by file into the destination.

        Files the source does not hold are left alone, so a synchronised
        folder never goes through an empty state.
        """
        copy = shutil.copy2 if self._config["preserve_permissions"] else shutil.copy
        entries = [
            path.relative_to(source_path)
            for path in source_path.rglob("*", recurse_symlinks=True)
        ]
        for relative in sorted(entries, key=_merge_order):
            source, target = source_path / relative, dest_path / relative
            if source.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            self._make_writable(target)
            copy(source, target)

    @staticmethod
    def _make_writable(path: Path) -> None:
        """Clear the read-only attribute that sync clients set on some files."""
        if path.is_file() and not path.stat().st_mode & stat.S_IWRITE:
            path.chmod(path.stat().st_mode | stat.S_IWRITE)

    def _create_backup(self, file_path: Path) -> None:
        """
        Create a backup of an existing file.

        Args:
            file_path: Path to file to backup

        Note:
            Uses UploaderUtils to generate unique backup path.
        """
        backup_path = UploaderUtils.generate_backup_path(file_path)
        shutil.copy2(file_path, backup_path)

    # ////////////////////////////////////////////////
    # VALIDATION METHODS
    # ////////////////////////////////////////////////

    def _validate_config(self) -> None:
        """
        Validate disk uploader configuration.

        Raises:
            UploadError: If configuration is invalid

        Note:
            Ensures all required boolean flags are present and valid.
        """
        required_keys = ["preserve_permissions", "overwrite", "create_backup"]

        for key in required_keys:
            if key not in self._config:
                raise UploadError(f"Missing required configuration key: {key}")

            if not isinstance(self._config[key], bool):
                raise UploadError(f"Configuration key '{key}' must be a boolean")

        if self._config.get("mode") not in ("merge", "replace"):
            raise UploadError(
                "Configuration key 'mode' must be 'merge' or 'replace' "
                f"(got {self._config.get('mode')!r})"
            )
