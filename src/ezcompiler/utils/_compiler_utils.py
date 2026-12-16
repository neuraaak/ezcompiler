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
from collections.abc import Mapping
from pathlib import Path
from typing import Any

# Local imports
from ..shared import CompilerConfig
from ..shared.exceptions.utils import (
    CompilerConfigValidationError,
    CompilerNotAvailableError,
    MainFileNotFoundError,
    OutputDirectoryError,
)
from ._file_utils import FileUtils

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

# Compiler options that request a folder build (PyInstaller, Nuitka).
_FOLDER_MODE_OPTIONS = ("onedir", "standalone")

# Every output-mode switch: the compilers emit the resolved one themselves.
_MODE_OPTIONS = frozenset({"onefile", *_FOLDER_MODE_OPTIONS})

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
            str | None: "Win32GUI" if console=False on Windows, None otherwise

        Note:
            Used by Cx_Freeze to determine executable base type.

        Example:
            >>> base = CompilerUtils.get_windows_base_for_console(False)
            >>> print(base)
            'Win32GUI'  # On Windows
        """
        import sys

        if sys.platform == "win32" and not console:
            return "Win32GUI"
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
        present. A folder-mode switch set to True (``onedir`` for PyInstaller,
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
        themselves; forwarding ``onefile``/``onedir``/``standalone`` as well
        would pass contradictory flags to the compiler.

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
