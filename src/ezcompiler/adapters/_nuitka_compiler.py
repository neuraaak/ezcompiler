# ///////////////////////////////////////////////////////////////
# NUITKA_COMPILER - Nuitka compiler implementation
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Nuitka compiler - Nuitka compiler implementation for EzCompiler.

This module provides a compiler implementation using Nuitka, which
can generate either a standalone folder or a single-file executable.

Protocols layer can use WARNING and ERROR log levels.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

# Third-party imports
from packaging.version import Version

# Local imports
from ..shared import CompilerConfig
from ..shared.exceptions import CompilationError
from .base_compiler import BaseCompiler

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

# Values of Nuitka's own "mode" option that produce a distributable program.
_PROGRAM_MODES = ("app", "onefile", "app-dist", "standalone")

# Options that choose the C compiler on Windows.
_C_COMPILER_OPTIONS = ("msvc", "zig", "mingw64")

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class NuitkaCompiler(BaseCompiler):
    """
    Nuitka compiler implementation.

    Handles project compilation using Nuitka, which can produce a
    standalone folder or a single-file executable depending on options.

    Attributes:
        _config: CompilerConfig with project settings
    """

    # ////////////////////////////////////////////////
    # INITIALIZATION
    # ////////////////////////////////////////////////

    def __init__(self, config: CompilerConfig) -> None:
        """
        Initialize Nuitka compiler.

        Args:
            config: CompilerConfig instance with project settings
        """
        super().__init__(config)
        self._zip_needed = True

    # ////////////////////////////////////////////////
    # COMPILER INTERFACE METHODS
    # ////////////////////////////////////////////////

    def get_compiler_name(self) -> str:
        """
        Get the name of this compiler.

        Returns:
            str: Display name "Nuitka"
        """
        return "Nuitka"

    def compile(self, console: bool = True) -> None:
        """
        Compile the project using Nuitka.

        Validates configuration, prepares output directory, builds Nuitka
        options from project settings, and runs compilation.

        Args:
            console: Whether to show console window (default: True)

        Raises:
            CompilationError: If compilation fails
        """
        try:
            # Validate and prepare
            self._validate_config()
            self._prepare_output_directory()

            # Choose output mode
            from ..utils._compiler_utils import CompilerUtils

            onefile = CompilerUtils.resolve_onefile_mode(self._config.compiler_options)
            self._zip_needed = not onefile

            cmd = self._build_command(console, onefile)

            # Run Nuitka
            self._run_compiler_process(cmd, "Nuitka")

            # Nuitka --standalone creates a subfolder named
            # "{main_stem}.dist" inside output-dir.
            if not onefile:
                main_stem = Path(self._config.main_file).stem
                self._flatten_output(self._config.output_folder / f"{main_stem}.dist")

        except Exception as e:
            if isinstance(e, CompilationError):
                raise
            raise CompilationError(f"Nuitka compilation failed: {str(e)}") from e

    # ////////////////////////////////////////////////
    # COMMAND BUILDING
    # ////////////////////////////////////////////////

    def _build_command(self, console: bool, onefile: bool) -> list[str]:
        """Build the full Nuitka command line."""
        from ..utils._compiler_utils import UPDATER_GUI_BUNDLE_DIR, CompilerUtils

        config = self._config
        options = config.compiler_options
        mode = options.get("mode")
        if mode is not None and mode not in _PROGRAM_MODES:
            raise CompilationError(
                f"Unsupported Nuitka mode {mode!r}: use one of "
                f"{', '.join(_PROGRAM_MODES)}."
            )
        cmd = [
            sys.executable,
            "-m",
            "nuitka",
            config.main_file,
            "--assume-yes-for-downloads",
            "--remove-output",
            f"--output-dir={config.output_folder}",
            f"--output-filename={config.executable_name}",
            "--onefile" if onefile else "--standalone",
        ]

        # Windows: use MSVC (Nuitka refuses MinGW64 on Python 3.13+), unless
        # the options choose a compiler: Nuitka refuses two of them.
        if sys.platform == "win32":
            if not any(options.get(key) for key in _C_COMPILER_OPTIONS):
                cmd.append("--msvc=latest")
            if not console and "windows-console-mode" not in options:
                cmd.append("--windows-console-mode=disable")

        # Icon support
        if config.icon:
            cmd.append(f"--windows-icon-from-ico={config.icon}")

        # Include data files
        cmd.extend(
            f"--include-data-file={file}={Path(file).name}"
            for file in config.include_files.get("files", [])
        )
        cmd.extend(
            f"--include-data-dir={folder}={folder}"
            for folder in config.include_files.get("folders", [])
        )
        cmd.extend(
            f"--include-data-file={file}={UPDATER_GUI_BUNDLE_DIR}/{file.name}"
            for file in CompilerUtils.updater_gui_files(config)
        )

        # Packages come with their submodules. Nuitka crashes when asked for a
        # built-in module, which has no file, as a package.
        cmd.extend(
            f"--include-module={pkg}"
            if pkg in sys.builtin_module_names
            else f"--include-package={pkg}"
            for pkg in config.packages
        )
        cmd.extend(f"--include-module={mod}" for mod in config.includes)

        # Exclude modules
        cmd.extend(f"--nofollow-import-to={mod}" for mod in config.excludes)

        if sys.platform == "win32":
            cmd.extend(self._windows_metadata_args())

        # Advanced options
        if config.debug:
            cmd.append("--debug")

        # The output mode is emitted above from the resolved value.
        cmd.extend(self._extra_option_args(CompilerUtils.without_mode_options(options)))
        return cmd

    def _windows_metadata_args(self) -> list[str]:
        """Return the Windows version-resource flags.

        Windows only stores up to four numbers: a pre-release such as
        ``1.2.0-rc.1`` is reported as ``1.2.0``.
        """
        config = self._config
        version = ".".join(str(part) for part in Version(config.version).release[:4])
        args = [
            f"--product-name={config.project_name}",
            f"--product-version={version}",
            f"--file-version={version}",
        ]
        if config.company_name:
            args.append(f"--company-name={config.company_name}")
            args.append(
                f"--copyright=Copyright (c) {datetime.now().year} {config.company_name}"
            )
        if config.project_description:
            args.append(f"--file-description={config.project_description}")
        return args

    @staticmethod
    def _extra_option_args(options: dict[str, Any]) -> list[str]:
        """Format compiler_options as Nuitka flags.

        ``{"option-name": "value"}`` gives ``--option-name=value``,
        ``{"option-flag": True}`` gives ``--option-flag`` (False is dropped)
        and a list repeats the option once per item.
        """
        args: list[str] = []
        for key, value in options.items():
            if isinstance(value, bool):
                if value:
                    args.append(f"--{key}")
            elif isinstance(value, list):
                args.extend(f"--{key}={item}" for item in value)
            else:
                args.append(f"--{key}={value}")
        return args
