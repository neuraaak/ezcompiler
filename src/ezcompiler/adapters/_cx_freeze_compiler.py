# ///////////////////////////////////////////////////////////////
# CX_FREEZE_COMPILER - Cx_Freeze compiler implementation
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Cx_Freeze compiler - Cx_Freeze compiler implementation for EzCompiler.

This module provides a compiler implementation using Cx_Freeze, which
creates a directory containing the executable and all dependencies.

Compilation is executed in a subprocess to isolate cx_Freeze stdout/stderr
from the main process (preserving DLP rendering).

Protocols layer can use WARNING and ERROR log levels.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import json
import sys
import tempfile
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

# Local imports
from ..shared import CompilerConfig
from ..shared.exceptions import CompilationError
from .base_compiler import BaseCompiler

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

# Options of cx_Freeze's Executable; every other option goes to build_exe.
_EXECUTABLE_OPTIONS = frozenset(
    {"copyright", "manifest", "trademarks", "uac_admin", "uac_uiaccess"}
)

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class CxFreezeCompiler(BaseCompiler):
    """
    Cx_Freeze compiler implementation.

    Handles project compilation using Cx_Freeze, which creates a
    directory structure containing the executable and all dependencies.
    The output is typically zipped for distribution.

    Compilation runs in a separate subprocess to prevent cx_Freeze
    output from interfering with the main process display (DLP).

    Attributes:
        _config: CompilerConfig with project settings

    Example:
        >>> config = CompilerConfig(...)
        >>> compiler = CxFreezeCompiler(config)
        >>> compiler.compile(console=True)
    """

    # ////////////////////////////////////////////////
    # INITIALIZATION
    # ////////////////////////////////////////////////

    def __init__(self, config: CompilerConfig) -> None:
        """
        Initialize Cx_Freeze compiler.

        Args:
            config: CompilerConfig instance with project settings

        Note:
            Cx_Freeze output requires zipping, so _zip_needed is set to True.
        """
        super().__init__(config)
        self._zip_needed = True  # Cx_Freeze always needs zipping

    # ////////////////////////////////////////////////
    # COMPILER INTERFACE METHODS
    # ////////////////////////////////////////////////

    def get_compiler_name(self) -> str:
        """
        Get the name of this compiler.

        Returns:
            str: Display name "Cx_Freeze"

        Example:
            >>> compiler = CxFreezeCompiler(config)
            >>> print(compiler.get_compiler_name())
            'Cx_Freeze'
        """
        return "Cx_Freeze"

    def compile(self, console: bool = True) -> None:
        """
        Compile the project using Cx_Freeze in a subprocess.

        Generates a temporary setup script and executes it in a separate
        process to isolate cx_Freeze stdout/stderr from the main process.

        Args:
            console: Whether to show console window (default: True)

        Raises:
            CompilationError: If compilation fails

        Note:
            On Windows with console=False, uses the "gui" base.
            Runs in subprocess to preserve DLP rendering in main process.

        Example:
            >>> config = CompilerConfig(...)
            >>> compiler = CxFreezeCompiler(config)
            >>> compiler.compile(console=False)
        """
        self._compile_executables([(self._config, console)])

    @staticmethod
    def can_build_together(targets: Sequence[CompilerConfig]) -> bool:
        """
        Tell whether several targets fit in a single cx_Freeze build.

        One ``setup()`` call runs one module analysis, so its ``build_exe``
        options are shared by every executable. Building the targets
        together is only faithful when they agree on everything those
        options carry.

        Args:
            targets: Per-target configurations (``CompilerConfig.for_target``)

        Returns:
            bool: True when one build can produce every executable
        """

        def _signature(config: CompilerConfig) -> tuple[Any, ...]:
            return (
                tuple(sorted(config.packages)),
                tuple(sorted(config.includes)),
                tuple(sorted(config.excludes)),
                json.dumps(config.compiler_options, sort_keys=True, default=str),
                config.optimize,
            )

        return len({_signature(t) for t in targets}) <= 1

    def compile_executables(self, targets: Sequence[CompilerConfig]) -> None:
        """
        Build several executables in one cx_Freeze run (shared libraries).

        Each target brings its entry point, console mode, executable name
        and icon; the shared ``build_exe`` options come from this compiler's
        own configuration. Call ``can_build_together`` first.

        Args:
            targets: Per-target configurations (``CompilerConfig.for_target``)

        Raises:
            CompilationError: If compilation fails
        """
        self._compile_executables([(t, t.console) for t in targets])

    def _compile_executables(
        self, executables: Sequence[tuple[CompilerConfig, bool]]
    ) -> None:
        """Run one cx_Freeze build producing every ``(config, console)`` pair."""
        try:
            # Validate and prepare
            self._validate_config()
            self._prepare_output_directory()

            # Prepare include files data
            data: list[str | tuple[str, str]] = list(self._get_include_files_data())

            # Determine base for executable ("gui" for no-console on Windows)
            from ..utils._compiler_utils import UPDATER_GUI_BUNDLE_DIR, CompilerUtils

            # cx_Freeze lays packages out under lib/ (not zipped by default).
            data.extend(
                (str(file), f"lib/{UPDATER_GUI_BUNDLE_DIR}/{file.name}")
                for file in CompilerUtils.updater_gui_files(self._config)
            )

            # Normalize version to PEP 440 format to avoid setuptools warning
            from packaging.version import Version

            normalized_version = str(Version(self._config.version))

            # Build default build_exe options
            build_exe_options = {
                "include_files": data,
                "packages": self._config.packages,
                "includes": self._config.includes,
                "excludes": self._config.excludes,
                "build_exe": str(self._config.output_folder),
                "optimize": 1 if self._config.optimize else 0,
                "silent_level": 0 if self._config.debug else 1,
            }

            # Merge with compiler-specific options (overrides defaults)
            executable_options: dict[str, Any] = {}
            if self._config.company_name:
                executable_options["copyright"] = (
                    f"Copyright (c) {datetime.now().year} {self._config.company_name}"
                )
            for key, value in self._config.compiler_options.items():
                if key in _EXECUTABLE_OPTIONS:
                    executable_options[key] = value
                else:
                    build_exe_options[key] = value

            entries = [
                {
                    "main_file": config.main_file,
                    "base": CompilerUtils.get_windows_base_for_console(console),
                    "target_name": f"{config.executable_name}.exe",
                    "icon": config.icon if config.icon else None,
                    "options": executable_options,
                }
                for config, console in executables
            ]
            first = entries[0]

            # Build setup script configuration
            setup_config = {
                "name": self._config.project_name,
                "version": normalized_version,
                "description": self._config.project_description,
                "author": self._config.author,
                "main_file": first["main_file"],
                "target_name": first["target_name"],
                "base": first["base"],
                "icon": first["icon"],
                "debug": self._config.debug,
                "build_exe_options": build_exe_options,
                "executables": entries,
            }

            # Generate and execute temporary setup script
            self._run_setup_subprocess(setup_config)

        except Exception as e:
            if isinstance(e, CompilationError):
                raise
            raise CompilationError(f"Cx_Freeze compilation failed: {str(e)}") from e

    # ////////////////////////////////////////////////
    # PRIVATE METHODS
    # ////////////////////////////////////////////////

    _SETUP_SCRIPT = """\
import sys
import json
import warnings
from pathlib import Path

sys.setrecursionlimit(5000)

from cx_Freeze import Executable, setup

config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))

# Get build_exe_options directly from config (already merged with compiler_options)
build_exe_options = config["build_exe_options"]

entries = config.get("executables") or [config]
executables = [
    Executable(
        entry["main_file"],
        base=entry["base"],
        target_name=entry["target_name"],
        icon=entry["icon"],
        init_script=entry.get("init_script"),
        **entry.get("options", {}),
    )
    for entry in entries
]

sys.argv = [sys.argv[0], "build_exe"]

with warnings.catch_warnings():
    warnings.filterwarnings("ignore", category=FutureWarning)
    setup(
        name=config["name"],
        version=config["version"],
        description=config["description"],
        author=config["author"],
        options={"build_exe": build_exe_options},
        executables=executables,
    )
"""

    def _run_setup_subprocess(self, setup_config: dict[str, Any]) -> None:
        """
        Execute cx_Freeze setup in a subprocess.

        Writes the configuration as a separate JSON file and runs
        a setup script that reads it, avoiding escape issues with
        inline JSON in Python strings.

        Args:
            setup_config: Configuration dictionary for the setup script

        Raises:
            CompilationError: If the subprocess fails
        """
        project_dir = Path(setup_config["main_file"]).resolve().parent

        # Write temporary config JSON file
        config_fd, config_file_str = tempfile.mkstemp(
            suffix="_cx_config.json", dir=str(project_dir)
        )
        config_file = Path(config_file_str)

        # Write temporary setup script
        script_fd, script_file_str = tempfile.mkstemp(
            suffix="_cx_setup.py", dir=str(project_dir)
        )
        script_file = Path(script_file_str)

        try:
            with open(config_fd, "w", encoding="utf-8") as f:
                json.dump(setup_config, f)

            with open(script_fd, "w", encoding="utf-8") as f:
                f.write(self._SETUP_SCRIPT)

            # Run cx_Freeze in subprocess, output streamed to a log file
            # The script sits next to the entry point (its folder is on
            # sys.path), but runs from the current directory: every path in
            # the config (entry points, build_exe, include files, icons) is
            # relative to it.
            self._run_compiler_process(
                [sys.executable, str(script_file), str(config_file)],
                "Cx_Freeze",
                cwd=Path.cwd(),
            )

        finally:
            script_file.unlink(missing_ok=True)
            config_file.unlink(missing_ok=True)
