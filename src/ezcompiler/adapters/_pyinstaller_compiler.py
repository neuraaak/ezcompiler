# ///////////////////////////////////////////////////////////////
# PYINSTALLER_COMPILER - PyInstaller compiler implementation
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
PyInstaller compiler - PyInstaller compiler implementation for EzCompiler.

This module provides a compiler implementation using PyInstaller, which
creates a single executable file with all dependencies bundled.

Compilation is executed in a subprocess to isolate PyInstaller stdout/stderr
from the main process (preserving DLP rendering).

Protocols layer can use WARNING and ERROR log levels.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import os
import sys
from pathlib import Path
from typing import Any

# Local imports
from ..shared import CompilerConfig
from ..shared.exceptions import CompilationError
from .base_compiler import BaseCompiler

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class PyInstallerCompiler(BaseCompiler):
    """
    PyInstaller compiler implementation.

    Handles project compilation using PyInstaller, which creates a
    single executable file with all dependencies bundled. Can generate
    either single-file or directory-based executables.

    Compilation runs in a separate subprocess to prevent PyInstaller
    output from interfering with the main process display (DLP).

    Attributes:
        _config: CompilerConfig with project settings

    Example:
        >>> config = CompilerConfig(...)
        >>> compiler = PyInstallerCompiler(config)
        >>> compiler.compile(console=True)
    """

    # ////////////////////////////////////////////////
    # INITIALIZATION
    # ////////////////////////////////////////////////

    def __init__(self, config: CompilerConfig) -> None:
        """
        Initialize PyInstaller compiler.

        Args:
            config: CompilerConfig instance with project settings

        Note:
            PyInstaller creates single files, so _zip_needed is set to False.
        """
        super().__init__(config)
        self._zip_needed = False  # PyInstaller creates single file

    # ////////////////////////////////////////////////
    # COMPILER INTERFACE METHODS
    # ////////////////////////////////////////////////

    def get_compiler_name(self) -> str:
        """
        Get the name of this compiler.

        Returns:
            str: Display name "PyInstaller (Packaged)"

        Example:
            >>> compiler = PyInstallerCompiler(config)
            >>> print(compiler.get_compiler_name())
            'PyInstaller (Packaged)'
        """
        return "PyInstaller (Packaged)"

    def compile(self, console: bool = True) -> None:
        """
        Compile the project using PyInstaller in a subprocess.

        Validates configuration, prepares output directory, builds
        PyInstaller command-line arguments, and runs compilation in
        a separate process to isolate stdout/stderr from the DLP.

        Args:
            console: Whether to show console window (default: True)

        Raises:
            CompilationError: If compilation fails

        Note:
            Adds version file if it exists. Includes all configured
            packages, includes, and applies excludes. Adds files and
            folders with appropriate data paths.

        Example:
            >>> config = CompilerConfig(...)
            >>> compiler = PyInstallerCompiler(config)
            >>> compiler.compile(console=False)
        """
        try:
            # Validate and prepare
            self._validate_config()
            self._prepare_output_directory()

            # Determine output type and ZIP behavior
            from ..utils._compiler_utils import CompilerUtils

            onefile = CompilerUtils.resolve_onefile_mode(self._config.compiler_options)
            self._zip_needed = not onefile

            cmd = self._build_command(console, onefile)

            # Run PyInstaller in subprocess, output streamed to a log file
            self._run_compiler_process(
                cmd, "PyInstaller", env=self._process_environment()
            )

            # PyInstaller --onedir creates a subfolder named after the
            # executable inside distpath.
            if not onefile:
                self._flatten_output(
                    self._config.output_folder / self._config.executable_name
                )

        except Exception as e:
            if isinstance(e, CompilationError):
                raise
            raise CompilationError(f"PyInstaller compilation failed: {str(e)}") from e

    # ////////////////////////////////////////////////
    # COMMAND BUILDING
    # ////////////////////////////////////////////////

    def _build_command(self, console: bool, onefile: bool) -> list[str]:
        """Build the full PyInstaller command line."""
        from ..utils._compiler_utils import UPDATER_GUI_BUNDLE_DIR, CompilerUtils

        config = self._config
        cmd = [
            sys.executable,
            "-m",
            "PyInstaller",
            config.main_file,
            "--console" if console else "--windowed",
            "--onefile" if onefile else "--onedir",
            "--clean",
            "-y",
            f"--distpath={config.output_folder}",
            f"--name={config.executable_name}",
        ]

        # Add version file if it exists
        if config.version_filename and Path(config.version_filename).exists():
            cmd.append(f"--version-file={config.version_filename}")

        # Add icon if specified
        if config.icon:
            cmd.append(f"--icon={config.icon}")

        # Include files and folders, hidden imports (packages and includes)
        # and excluded modules
        cmd.extend(
            f"--add-data={file};." for file in config.include_files.get("files", [])
        )
        cmd.extend(
            f"--add-data={folder};{folder}"
            for folder in config.include_files.get("folders", [])
        )
        cmd.extend(
            f"--add-data={file};{UPDATER_GUI_BUNDLE_DIR}"
            for file in CompilerUtils.updater_gui_files(config)
        )
        cmd.extend(
            f"--hidden-import={pkg}" for pkg in config.packages + config.includes
        )
        # A hidden import alone leaves out the submodules imported dynamically.
        cmd.extend(f"--collect-submodules={pkg}" for pkg in config.packages)
        cmd.extend(f"--exclude-module={mod}" for mod in config.excludes)

        # Advanced options
        if config.optimize:
            cmd.append("--optimize=1")
        if config.strip:
            cmd.append("--strip")
        if config.debug:
            cmd.append("--debug=all")

        # The output mode is emitted above from the resolved value.
        cmd.extend(
            self._extra_option_args(
                CompilerUtils.without_mode_options(config.compiler_options)
            )
        )
        return cmd

    def _process_environment(self) -> dict[str, str]:
        """Return the PyInstaller environment.

        PyInstaller looks for submodules before it adds the folder of the
        entry point to its search path: packages of a ``src/main.py`` project
        are only found through PYTHONPATH.
        """
        env = dict(os.environ)
        paths = [str(Path(self._config.main_file).resolve().parent)]
        if env.get("PYTHONPATH"):
            paths.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(paths)
        return env

    @staticmethod
    def _extra_option_args(options: dict[str, Any]) -> list[str]:
        """Format compiler_options as PyInstaller flags.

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
