# ///////////////////////////////////////////////////////////////
# COMPILER_UTILS - Compiler-specific utility functions
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Compiler utilities - Compiler-specific utility functions for EzCompiler.

This module provides specialized utility functions for compiler operations,
including configuration validation, output directory preparation, and include
files formatting. Uses thematic utils (FileUtils, ValidationUtils) internally.

Utils layer can only use DEBUG and ERROR log levels.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import hashlib
import shutil
import zipfile
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

# Local imports
from ..shared import CompilerConfig
from ..shared.exceptions.utils import (
    CompilerConfigValidationError,
    CompilerNotAvailableError,
    MainFileNotFoundError,
    OutputDirectoryError,
    TargetMergeConflictError,
)
from ._file_utils import FileUtils

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

# Compiler options that request a folder build (PyInstaller, Nuitka).
_FOLDER_MODE_OPTIONS = ("onedir", "standalone")

# Every output-mode switch: the compilers emit the resolved one themselves.
_MODE_OPTIONS = frozenset({"onefile", "mode", *_FOLDER_MODE_OPTIONS})

# eztuf's GUI installer for the only supported target (Windows x86_64), and
# where eztuf.get_updater_path() looks for it: next to the eztuf package.
UPDATER_GUI_TARGET = "x86_64-pc-windows-msvc"
UPDATER_GUI_BUNDLE_DIR = f"eztuf/bin/{UPDATER_GUI_TARGET}"

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class CompilerUtils:
    """
    Utility class for compiler-specific operations.

    Provides static methods for compiler-related tasks such as configuration
    validation, output directory preparation, and include files formatting.
    Uses thematic utils (FileUtils, ValidationUtils) internally.

    Example:
        >>> config = CompilerConfig(...)
        >>> CompilerUtils.validate_compiler_config(config)
        >>> CompilerUtils.prepare_compiler_output_directory(config)
        >>> files = CompilerUtils.format_include_files_data(config)
    """

    # ////////////////////////////////////////////////
    # VALIDATION METHODS
    # ////////////////////////////////////////////////

    # Deliberate revalidation (defense in depth): CompilerConfig is a mutable
    # dataclass, so the state validated by __post_init__ may have changed between
    # construction and the call to compile(). This check is replayed right before
    # the compilation — it is not
    # pas une duplication morte mais un garde-fou au point d'usage.
    @staticmethod
    def validate_compiler_config(config: CompilerConfig) -> None:
        """
        Validate configuration for compilation.

        Checks that all required configuration fields are present
        and valid (main file exists, output folder is set).

        Args:
            config: CompilerConfig instance to validate

        Raises:
            MainFileNotFoundError: If main file doesn't exist or is required but missing
            OutputDirectoryError: If output folder is not set

        Note:
            Uses FileUtils for file existence checks.

        Example:
            >>> config = CompilerConfig(...)
            >>> CompilerUtils.validate_compiler_config(config)
        """
        if not config.main_file:
            raise CompilerConfigValidationError("Main file is required")

        main_file_path = Path(config.main_file)
        if not main_file_path.exists() or not main_file_path.is_file():
            raise MainFileNotFoundError(f"Main file not found: {config.main_file}")

        if not config.output_folder:
            raise OutputDirectoryError("Output folder is required")

    # ////////////////////////////////////////////////
    # PREPARATION METHODS
    # ////////////////////////////////////////////////

    @staticmethod
    def prepare_compiler_output_directory(config: CompilerConfig) -> None:
        """
        Prepare the output directory for compilation.

        Creates the output directory if it doesn't exist, including
        any parent directories as needed.

        Args:
            config: CompilerConfig instance with output_folder path

        Note:
            Uses FileUtils.create_directory_if_not_exists() internally.

        Example:
            >>> config = CompilerConfig(..., output_folder=Path("dist"))
            >>> CompilerUtils.prepare_compiler_output_directory(config)
        """
        FileUtils.create_directory_if_not_exists(config.output_folder)

    # ////////////////////////////////////////////////
    # DATA FORMATTING METHODS
    # ////////////////////////////////////////////////

    @staticmethod
    def format_include_files_data(config: CompilerConfig) -> list[str]:
        """
        Format include files data for compilation.

        Combines individual files and folders from configuration,
        formatting folders with trailing slashes for compatibility
        with different compilers.

        Args:
            config: CompilerConfig instance with include_files

        Returns:
            list[str]: List of formatted include paths

        Note:
            Files are included as-is, folders are formatted with
            trailing slashes for Cx_Freeze compatibility.

        Example:
            >>> config.include_files = {
            ...     "files": ["config.yaml"],
            ...     "folders": ["lib", "assets"]
            ... }
            >>> files = CompilerUtils.format_include_files_data(config)
            >>> print(files)
            ['config.yaml', 'lib/', 'assets/']
        """
        files = config.include_files.get("files", [])
        folders = [f"{folder}/" for folder in config.include_files.get("folders", [])]
        return files + folders

    @staticmethod
    def updater_gui_binary(config: CompilerConfig) -> Path | None:
        """Return eztuf's GUI installer to embed, or None when not requested.

        The binary ships in the eztuf wheel. It is copied into the bundle
        under ``UPDATER_GUI_BUNDLE_DIR``, relative to the directory holding
        the frozen ``eztuf`` package, because ``install_gui_update`` looks
        for it there at runtime.

        Args:
            config: CompilerConfig; only ``tuf_updater_gui`` is read.

        Returns:
            Path | None: The binary on the build machine, or None.

        Raises:
            CompilerNotAvailableError: If eztuf is not installed or its
                installation holds no Windows GUI binary (e.g. a source
                build).
        """
        if not config.tuf_updater_gui:
            return None
        try:
            from eztuf import get_updater_path  # noqa: PLC0415
        except ImportError as exc:
            raise CompilerNotAvailableError(
                "tuf_updater_gui requires eztuf; install ezcompiler[eztuf]"
            ) from exc
        try:
            return get_updater_path(target=UPDATER_GUI_TARGET, gui=True)
        except (OSError, ValueError) as exc:
            raise CompilerNotAvailableError(
                f"eztuf GUI installer unavailable for tuf_updater_gui: {exc}"
            ) from exc

    @staticmethod
    def updater_gui_files(config: CompilerConfig) -> list[Path]:
        """Return the files to embed under ``UPDATER_GUI_BUNDLE_DIR``.

        Args:
            config: CompilerConfig; only the ``tuf_updater_gui`` options are
                read.

        Returns:
            list[Path]: The GUI installer and its icon, if one is set. Empty
                when the GUI installer is not requested.

        Raises:
            CompilerNotAvailableError: See ``updater_gui_binary``.
        """
        binary = CompilerUtils.updater_gui_binary(config)
        if binary is None:
            return []
        if not config.tuf_updater_gui_icon:
            return [binary]
        return [binary, Path(config.tuf_updater_gui_icon)]

    # ////////////////////////////////////////////////
    # COMPILER-SPECIFIC HELPERS
    # ////////////////////////////////////////////////

    @staticmethod
    def get_windows_base_for_console(console: bool) -> str | None:
        """
        Get Windows base executable type based on console setting.

        Args:
            console: Whether to show console window

        Returns:
            str | None: "gui" if console=False on Windows, None otherwise

        Note:
            Used by Cx_Freeze to determine executable base type.

        Example:
            >>> base = CompilerUtils.get_windows_base_for_console(False)
            >>> print(base)
            'gui'  # On Windows
        """
        import sys

        if sys.platform == "win32" and not console:
            return "gui"
        return None

    @staticmethod
    def check_onefile_mode() -> bool:
        """
        Check if onefile mode is requested via command-line arguments.

        Returns:
            bool: True if --onefile is in sys.argv, False otherwise

        Note:
            Used by PyInstaller and Nuitka to determine output format.

        Example:
            >>> # When run with: python script.py --onefile
            >>> is_onefile = CompilerUtils.check_onefile_mode()
            >>> print(is_onefile)
            True
        """
        import sys

        return "--onefile" in sys.argv

    @staticmethod
    def resolve_onefile_mode(compiler_options: Mapping[str, Any] | None) -> bool:
        """
        Resolve the effective single-file mode for PyInstaller and Nuitka.

        ``compiler_options["onefile"]`` is the documented switch and wins when
        present, then Nuitka's own ``mode`` ("onefile" or "app" for a single
        file). A folder-mode switch set to True (``onedir`` for PyInstaller,
        ``standalone`` for Nuitka) forces folder mode. Otherwise the legacy
        ``--onefile`` command-line flag decides (see ``check_onefile_mode``).

        The result drives the compiler arguments, the output layout and the
        ZIP decision, so all three agree.

        Args:
            compiler_options: The configuration's compiler options, or None

        Returns:
            bool: True for a single-file build, False for a folder build

        Example:
            >>> CompilerUtils.resolve_onefile_mode({"onefile": True})
            True
        """
        options = compiler_options or {}
        if "onefile" in options:
            return bool(options["onefile"])
        if "mode" in options:
            return options["mode"] in ("onefile", "app")
        if any(options.get(key) is True for key in _FOLDER_MODE_OPTIONS):
            return False
        return CompilerUtils.check_onefile_mode()

    @staticmethod
    def without_mode_options(
        compiler_options: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        """
        Drop the output-mode switches from compiler options.

        The compilers emit the mode flag resolved by ``resolve_onefile_mode``
        themselves; forwarding ``onefile``/``onedir``/``standalone``/``mode``
        as well would pass contradictory flags to the compiler.

        Args:
            compiler_options: The configuration's compiler options, or None

        Returns:
            dict: The remaining options, to forward as is
        """
        return {
            key: value
            for key, value in (compiler_options or {}).items()
            if key not in _MODE_OPTIONS
        }

    # ////////////////////////////////////////////////
    # MULTI-TARGET MERGE
    # ////////////////////////////////////////////////

    @staticmethod
    def clear_folder(folder: Path, keep: Collection[Path] = ()) -> None:
        """
        Delete the content of a folder, except the paths to keep.

        Links are removed without following them.

        Args:
            folder: Folder to empty (nothing happens when it is missing)
            keep: Resolved paths left in place, with everything below them
        """
        if not folder.is_dir():
            return
        for entry in folder.resolve().iterdir():
            if entry in keep:
                continue
            if entry.is_junction():
                entry.rmdir()
            elif entry.is_symlink() or not entry.is_dir():
                entry.unlink()
            elif any(entry in kept.parents for kept in keep):
                CompilerUtils.clear_folder(entry, keep)
            else:
                shutil.rmtree(entry)

    @staticmethod
    def merge_target_outputs(sources: Mapping[str, Path], destination: Path) -> int:
        """
        Merge each target's build folder into one bundle.

        Files shared by several targets (the Python runtime, common
        libraries, data files) must be identical: the first copy is kept,
        the others are checked against it. Two zip archives holding the same
        members with the same content count as identical, since compilers
        rebuild them (PyInstaller's ``base_library.zip``) with different
        bytes on each run. Two targets putting
        different content at the same relative path is a conflict, never
        resolved silently, since one executable would then run with the
        other's file.

        Args:
            sources: Build folder of each target, in merge order
            destination: Bundle folder (created when missing)

        Returns:
            int: Number of files copied into ``destination``

        Raises:
            TargetMergeConflictError: If two targets produce different files
                at the same path; nothing is copied in that case
        """
        owners: dict[Path, tuple[str, Path, str]] = {}
        conflicts: list[str] = []
        for name, source in sources.items():
            for path in sorted(p for p in Path(source).rglob("*") if p.is_file()):
                relative = path.relative_to(source)
                digest = CompilerUtils._file_digest(path)
                previous = owners.get(relative)
                if previous is None:
                    owners[relative] = (name, path, digest)
                elif previous[2] != digest and not CompilerUtils._same_archive(
                    previous[1], path
                ):
                    conflicts.append(f"{relative} ({previous[0]} / {name})")
        if conflicts:
            shown = ", ".join(conflicts[:10])
            more = f" and {len(conflicts) - 10} more" if len(conflicts) > 10 else ""
            raise TargetMergeConflictError(
                f"Targets produce different files at the same path: {shown}{more}. "
                "Align their packages/includes/excludes, or check that they are "
                "built from the same environment."
            )

        destination.mkdir(parents=True, exist_ok=True)
        for relative, (_, path, _) in owners.items():
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
        return len(owners)

    @staticmethod
    def _same_archive(first: Path, second: Path) -> bool:
        """True when two zip archives hold the same members, byte for byte."""
        if not (zipfile.is_zipfile(first) and zipfile.is_zipfile(second)):
            return False
        try:
            with zipfile.ZipFile(first) as a, zipfile.ZipFile(second) as b:
                names = sorted(a.namelist())
                if names != sorted(b.namelist()):
                    return False
                return all(a.read(name) == b.read(name) for name in names)
        except (zipfile.BadZipFile, OSError):
            return False

    @staticmethod
    def _file_digest(path: Path) -> str:
        """SHA-256 of a file, read in chunks."""
        digest = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
