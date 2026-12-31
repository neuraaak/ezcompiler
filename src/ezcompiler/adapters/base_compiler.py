# ///////////////////////////////////////////////////////////////
# BASE_COMPILER - Abstract compiler interface
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Base compiler - Abstract base class for EzCompiler compilers.

This module defines the abstract base class that all compiler implementations
must inherit from, establishing the interface and common functionality for
project compilation operations.

Protocols layer can use WARNING and ERROR log levels.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import contextlib
import shutil
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from pathlib import Path

# Local imports
from ..shared import CompilerConfig
from ..shared.exceptions import CompilationError

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

# Lines of the log tail quoted in a timeout error.
_TIMEOUT_TAIL_LINES = 20

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


# The structural contract (Port) is defined by ``types.CompilerPort`` (Protocol).
# This class stays a *concrete* abstract base: it conforms to the Port and
# factors out the shared behavior (config, validation, error parsing).
# The boundaries (factory, CompilationResult) are typed through the Port, not this base.
class BaseCompiler(ABC):
    """
    Abstract base class for project compilers.

    Defines the interface that all compiler implementations must follow.
    Provides common functionality for compilation operations and enforces
    the contract for concrete compiler classes.

    Attributes:
        _config: CompilerConfig instance with project settings
        _zip_needed: Whether compilation output needs to be zipped

    Example:
        >>> # Cannot instantiate directly, must subclass
        >>> class MyCompiler(BaseCompiler):
        ...     def compile(self, console=True) -> None:
        ...         pass
        ...     def get_compiler_name(self) -> str:
        ...         return "MyCompiler"
    """

    # ////////////////////////////////////////////////
    # INITIALIZATION
    # ////////////////////////////////////////////////

    def __init__(self, config: CompilerConfig) -> None:
        """
        Initialize the compiler with configuration.

        Args:
            config: CompilerConfig instance with project settings
        """
        self._config = config
        self._zip_needed = False

    # ////////////////////////////////////////////////
    # PROPERTIES
    # ////////////////////////////////////////////////

    @property
    def config(self) -> CompilerConfig:
        """
        Get the compiler configuration.

        Returns:
            CompilerConfig: Configuration instance with project settings
        """
        return self._config

    @property
    def zip_needed(self) -> bool:
        """
        Whether the compiled project needs to be zipped.

        Returns:
            bool: True if output should be zipped, False otherwise

        Note:
            Subclasses set this based on their output format.
            Cx_Freeze sets to True, PyInstaller sets to False.
        """
        return self._zip_needed

    # ////////////////////////////////////////////////
    # ABSTRACT METHODS
    # ////////////////////////////////////////////////

    @abstractmethod
    def compile(self, console: bool = True) -> None:
        """
        Compile the project.

        This method must be implemented by all subclasses to handle
        the actual compilation using their respective compiler.

        Args:
            console: Whether to show console window (default: True)

        Raises:
            CompilationError: If compilation fails

        Example:
            >>> compiler = PyInstallerCompiler(config)
            >>> compiler.compile(console=False)
        """

    @abstractmethod
    def get_compiler_name(self) -> str:
        """
        Get the name of this compiler.

        Returns:
            str: Display name of the compiler

        Example:
            >>> compiler = PyInstallerCompiler(config)
            >>> name = compiler.get_compiler_name()
            >>> print(name)
            'PyInstaller (Packaged)'
        """

    # ////////////////////////////////////////////////
    # VALIDATION AND PREPARATION METHODS
    # ////////////////////////////////////////////////

    def _validate_config(self) -> None:
        """
        Validate configuration for this compiler.

        Checks that all required configuration fields are present
        and valid (main file exists, output folder is set).

        Raises:
            CompilationError: If validation fails

        Note:
            Called at the start of compile() to ensure config is valid.
            Uses CompilerUtils internally.
        """
        from ..utils._compiler_utils import CompilerUtils

        CompilerUtils.validate_compiler_config(self._config)

    def _prepare_output_directory(self) -> None:
        """
        Prepare the output directory for compilation.

        Creates the output directory if it doesn't exist, including
        any parent directories as needed.

        Note:
            Called before compilation to ensure output directory is ready.
            Uses CompilerUtils internally.
        """
        from ..utils._compiler_utils import CompilerUtils

        CompilerUtils.prepare_compiler_output_directory(self._config)

    def _run_compiler_process(
        self,
        cmd: Sequence[str],
        label: str,
        cwd: str | Path | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        """
        Run the compiler with the configured deadline and bounded output.

        The combined output goes to a log file in the temp directory and only
        its tail is read back. The log is deleted on success and kept on
        failure or timeout, with its path in the error.

        Args:
            cmd: Argument vector of the compiler
            label: Compiler name used in error messages (e.g. "Nuitka")
            cwd: Working directory of the compiler process
            env: Environment of the compiler process (default: inherited)

        Raises:
            CompilationError: If the compiler fails, cannot start, or
                exceeds ``config.compile_timeout``
        """
        from ..utils._process_utils import ProcessUtils

        timeout = self._config.compile_timeout
        try:
            result = ProcessUtils.run_bounded(
                cmd,
                timeout=timeout,
                cwd=cwd,
                env=env,
                log_prefix=f"ezcompiler-{label.lower()}-",
            )
        except OSError as e:
            raise CompilationError(f"{label} could not be started: {e}") from e

        if result.timed_out:
            last_lines = "\n".join(result.tail.splitlines()[-_TIMEOUT_TAIL_LINES:])
            raise CompilationError(
                f"{label} compilation did not finish within {timeout:g} s "
                "(compile_timeout) and was stopped with its child processes. "
                f"Full log kept at {result.log_path}\n{last_lines}"
            )
        if result.returncode != 0:
            error_detail = self._extract_error_summary(result.tail)
            raise CompilationError(
                f"{label} compilation failed: {error_detail}\n"
                f"Full log kept at {result.log_path}"
            )

        with contextlib.suppress(OSError):
            result.log_path.unlink()

    @staticmethod
    def _extract_error_summary(raw_output: str) -> str:
        """
        Extract a concise error summary from compiler subprocess output.

        Filters out verbose INFO/WARNING lines and keeps only meaningful
        error information (ERROR lines, Traceback, and final exception).

        Args:
            raw_output: Raw stderr or stdout from subprocess

        Returns:
            str: Concise error message
        """
        lines = raw_output.splitlines()

        # Try to extract the last traceback + exception
        traceback_start = None
        for i, line in enumerate(lines):
            if line.strip().startswith("Traceback"):
                traceback_start = i

        if traceback_start is not None:
            # Get from last Traceback to end, skip Nuitka-Reports lines
            tb_lines = [
                line
                for line in lines[traceback_start:]
                if not line.startswith("Nuitka-Reports:")
            ]
            return "\n".join(tb_lines).strip()

        # Fallback: extract ERROR lines
        error_lines = [
            line for line in lines if "ERROR" in line or "error:" in line.lower()
        ]
        if error_lines:
            return "\n".join(error_lines).strip()

        # Last resort: return last 5 non-empty lines
        non_empty = [line for line in lines if line.strip()]
        return "\n".join(non_empty[-5:]).strip()

    def _flatten_output(self, nested: Path) -> None:
        """Move the contents of ``nested`` up into ``output_folder``.

        PyInstaller ``--onedir`` and Nuitka ``--standalone`` build into a
        subfolder of the output directory: flattening it gives every
        compiler the Cx_Freeze layout. An existing entry is replaced.
        """
        if not nested.is_dir():
            return
        # Without an extension (Linux), the executable has the subfolder's
        # own name: move the subfolder aside first so it cannot collide.
        staged = nested.with_name(f"{nested.name}.ezcompiler-flatten")
        if staged.exists():
            shutil.rmtree(staged)
        nested.rename(staged)
        nested = staged
        for item in nested.iterdir():
            dest = self._config.output_folder / item.name
            if dest.is_dir():
                shutil.rmtree(dest)
            elif dest.exists():
                dest.unlink()
            shutil.move(str(item), str(dest))
        nested.rmdir()

    def _get_include_files_data(self) -> list[str]:
        """
        Get formatted include files data for compilation.

        Combines individual files and folders from configuration,
        formatting folders with trailing slashes for compatibility.

        Returns:
            list[str]: List of formatted include paths

        Note:
            Uses CompilerUtils internally.

        Example:
            >>> config.include_files = {
            ...     "files": ["config.yaml"],
            ...     "folders": ["lib", "assets"]
            ... }
            >>> files = compiler._get_include_files_data()
            >>> print(files)
            ['config.yaml', 'lib/', 'assets/']
        """
        from ..utils._compiler_utils import CompilerUtils

        return CompilerUtils.format_include_files_data(self._config)
