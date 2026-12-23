# ///////////////////////////////////////////////////////////////
# COMPILER_SERVICE - Compilation orchestration service
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Compiler service - Compilation orchestration service for EzCompiler.

This module provides the CompilerService class that orchestrates project
compilation using different compiler backends (Cx_Freeze, PyInstaller, Nuitka).

Services layer can use WARNING and ERROR log levels.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import contextlib
import logging
import shutil
import sys
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Literal

# Third-party imports
from rich.prompt import Prompt

from .._types import CompilerPort

# Local imports
from ..adapters import CompilerFactory
from ..shared import CompilationResult, CompilerConfig
from ..shared.exceptions import CompilationError, ConfigurationError
from ..utils import CompilerUtils, ZipUtils, expand_env_vars
from ..utils.validators import validate_compiler_name

# ///////////////////////////////////////////////////////////////
# TYPE ALIASES
# ///////////////////////////////////////////////////////////////

_CompilerName = Literal["Cx_Freeze", "PyInstaller", "Nuitka"]

_logger = logging.getLogger(__name__)


def _union(lists: Iterable[list[str]]) -> list[str]:
    """Merge lists, keeping the first occurrence order."""
    merged: dict[str, None] = {}
    for items in lists:
        merged.update(dict.fromkeys(items))
    return list(merged)


# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class CompilerService:
    """
    Compilation orchestration service.

    Orchestrates project compilation using different compiler backends.
    Handles compiler selection, validation, and execution.

    Attributes:
        _config: CompilerConfig instance with project settings

    Example:
        >>> config = CompilerConfig(...)
        >>> service = CompilerService(config)
        >>> result = service.compile(console=True, compiler="PyInstaller")
        >>> print(result.zip_needed)
        False
    """

    # ////////////////////////////////////////////////
    # INITIALIZATION
    # ////////////////////////////////////////////////

    def __init__(self, config: CompilerConfig) -> None:
        """
        Initialize the compiler service.

        Args:
            config: CompilerConfig instance with project settings

        Raises:
            ConfigurationError: If config is None or invalid
        """
        if not config:
            raise ConfigurationError("CompilerConfig is required")

        self._config = config
        self._compiler_instance: CompilerPort | None = None

    # ////////////////////////////////////////////////
    # COMPILATION METHODS
    # ////////////////////////////////////////////////

    def compile(
        self,
        console: bool = True,
        compiler: _CompilerName | None = None,
        targets: Sequence[str] | None = None,
    ) -> CompilationResult:
        """
        Compile the project using specified or auto-selected compiler.

        Validates configuration, selects compiler if not specified, and
        executes compilation. Returns result with zip_needed flag.

        Args:
            console: Whether to show console window (default: True)
            compiler: Compiler to use or None for auto-selection
                - "Cx_Freeze": Creates directory with dependencies
                - "PyInstaller": Creates single executable
                - "Nuitka": Creates standalone folder or single executable
                - None: Use config compiler, or prompt user if none set
            targets: For a project declaring targets, the ones to build
                (None: all of them). Each target uses its own console mode,
                so ``console`` only applies to a single-executable project.

        Returns:
            CompilationResult: Result with zip_needed flag and compiler instance

        Raises:
            ConfigurationError: If project not initialized, or a target is unknown
            CompilationError: If compilation fails

        Example:
            >>> service = CompilerService(config)
            >>> result = service.compile(console=False, compiler="PyInstaller")
            >>> if result.zip_needed:
            ...     # Create ZIP archive
        """
        try:
            # Determine compiler choice
            compiler_choice = self._determine_compiler(compiler)

            # Validate compiler choice
            if not validate_compiler_name(compiler_choice):
                raise CompilationError(f"Invalid compiler: {compiler_choice}")

            # Ensure output directory exists (moved out of CompilerConfig to avoid side effects)
            self._config.output_folder.mkdir(parents=True, exist_ok=True)

            if self._config.targets:
                return self._compile_targets(compiler_choice, targets)
            if targets:
                self._config.select_targets(list(targets))  # raises: no targets

            # Create and execute compiler
            self._compiler_instance = self._create_compiler(compiler_choice)
            self._compiler_instance.compile(console=console)

            return CompilationResult(
                zip_needed=self._compiler_instance.zip_needed,
                compiler_name=compiler_choice,
                compiler_instance=self._compiler_instance,
            )
        except CompilationError:
            raise
        except ConfigurationError:
            raise
        except Exception as e:
            raise CompilationError(f"Compilation failed: {str(e)}") from e

    def use_existing_build(
        self,
        compiler: _CompilerName | None = None,
    ) -> CompilationResult:
        """
        Reuse a previous build from output_folder instead of compiling.

        Resolves the compiler (without running it) so downstream stages
        (zip, installer, release) can resume from an already compiled
        output folder.

        Args:
            compiler: Compiler used for the previous build, or None to use
                config.compiler (or prompt when unset)

        Returns:
            CompilationResult: Result describing the existing build

        Raises:
            CompilationError: If output_folder is missing or empty, or the
                compiler name is invalid

        Example:
            >>> service = CompilerService(config)
            >>> result = service.use_existing_build(compiler="Cx_Freeze")
        """
        output_folder = Path(self._config.output_folder)
        if not output_folder.is_dir() or not any(output_folder.iterdir()):
            raise CompilationError(
                f"No existing build found in {output_folder}. "
                "Run the pipeline without --skip-build first."
            )

        compiler_choice = self._determine_compiler(compiler)
        if not validate_compiler_name(compiler_choice):
            raise CompilationError(f"Invalid compiler: {compiler_choice}")

        self._compiler_instance = self._create_compiler(compiler_choice)
        # Mirror the compilers' runtime rule: Cx_Freeze always produces a
        # folder; PyInstaller/Nuitka only skip zipping in single-file mode.
        # A bundle of several executables is always a folder.
        zip_needed = (
            bool(self._config.targets)
            or compiler_choice == "Cx_Freeze"
            or not CompilerUtils.resolve_onefile_mode(self._config.compiler_options)
        )

        return CompilationResult(
            zip_needed=zip_needed,
            compiler_name=compiler_choice,
            compiler_instance=self._compiler_instance,
        )

    # ////////////////////////////////////////////////
    # MULTI-TARGET COMPILATION
    # ////////////////////////////////////////////////

    def _compile_targets(
        self, compiler_choice: str, targets: Sequence[str] | None
    ) -> CompilationResult:
        """
        Build the selected targets and assemble them into the bundle.

        cx_Freeze builds every executable in one run (one shared module
        analysis). PyInstaller and Nuitka compile each target alone into its
        staging folder, then the folders are merged into ``output_folder``;
        a file two targets produce differently stops the merge. Staging folders are removed after a successful merge and kept
        after a failure, for inspection.

        ``output_folder`` is emptied first, so that a file left by an older
        build cannot reach the bundle.

        Args:
            compiler_choice: Resolved compiler name
            targets: Targets to build (None: all)

        Returns:
            CompilationResult: Result for the bundle (always zipped)

        Raises:
            ConfigurationError: If a requested target is unknown
            CompilationError: If a compilation or the merge fails
        """
        names = self._config.select_targets(list(targets) if targets else None)
        target_configs = [
            self._config.for_target(name, compiler_choice) for name in names
        ]

        if compiler_choice == "Cx_Freeze":
            return self._compile_cx_freeze_together(target_configs)

        self._clear_output_folder()
        staging: dict[str, Path] = {}
        compiler_instance: CompilerPort | None = None
        for name, target_config in zip(names, target_configs, strict=True):
            staging_dir = Path(target_config.output_folder)
            # The staging folder belongs to ezcompiler: start it clean so a
            # file left by an older build cannot reach the bundle.
            if staging_dir.exists():
                shutil.rmtree(staging_dir)
            staging_dir.mkdir(parents=True)
            compiler_instance = self._create_compiler(compiler_choice, target_config)
            compiler_instance.compile(console=target_config.console)
            staging[name] = staging_dir

        if compiler_instance is None:  # select_targets never returns an empty list
            raise CompilationError("No target to compile")
        CompilerUtils.merge_target_outputs(staging, self._config.output_folder)
        for staging_dir in staging.values():
            shutil.rmtree(staging_dir, ignore_errors=True)
        staging_root = self._config.staging_root
        if staging_root.is_dir() and not any(staging_root.iterdir()):
            staging_root.rmdir()

        self._compiler_instance = compiler_instance
        return CompilationResult(
            zip_needed=True,
            compiler_name=compiler_choice,
            compiler_instance=compiler_instance,
        )

    def _clear_output_folder(self) -> None:
        """
        Empty ``output_folder`` before a multi-target build.

        The TUF tree and its signing keys (``<output_folder>/repo`` by
        default), the disk publication folders, the installer output and the
        build's own input files are kept when they lie inside. A folder that holds the project itself
        is left alone, with a warning.
        """
        config = self._config
        folder = Path(config.output_folder).resolve()
        repo_dir = config.tuf_repo_dir or folder / "repo"
        entry_points = [Path(t.main_file).resolve() for t in config.targets.values()]
        inputs = [
            *config.include_files.get("files", []),
            *config.include_files.get("folders", []),
            config.icon,
            *(t.icon for t in config.targets.values()),
            *(config.target_version_filename(name) for name in config.targets),
            repo_dir,
            config.tuf_keys_dir,
            *self._disk_publication_folders(),
            config.installer.output_dir,
            config.installer.iss_path,
            config.installer.license_file,
        ]
        keep = {Path(path).expanduser().resolve() for path in inputs if path}
        holds_project = any(
            path == folder or folder in path.parents
            for path in (Path.cwd().resolve(), *entry_points)
        )
        if holds_project or folder in keep:
            _logger.warning(
                "%s also holds project files: it is not cleared, so files of a "
                "previous build may stay in the bundle. Use a dedicated "
                "output_folder.",
                folder,
            )
            return
        CompilerUtils.clear_folder(folder, keep)

    def _disk_publication_folders(self) -> list[str]:
        """Publication folders on disk, environment variables expanded.

        A folder whose variable is not set on this machine cannot have been
        published to from here: it is left out rather than failing the build.
        """
        config = self._config
        folders = []
        for destination, endpoint in (
            (config.repo_destination, config.repo_endpoint),
            (config.release_destination, config.release_endpoint),
        ):
            if destination == "disk":
                with contextlib.suppress(ConfigurationError):
                    folders.append(expand_env_vars(endpoint))
        return folders

    def _compile_cx_freeze_together(
        self, target_configs: list[CompilerConfig]
    ) -> CompilationResult:
        """
        Build every target with one cx_Freeze ``setup()`` (shared libs).

        One build means one module analysis and one ``lib/library.zip`` for
        all executables, so building targets apart and merging them would
        always conflict on that file. When the targets' module lists differ,
        the build takes the union of ``packages`` and ``includes`` and only
        the ``excludes`` every target shares (a module one target needs
        cannot be left out), with a warning.

        Raises:
            CompilationError: If the targets' cx_Freeze options differ (they
                are build-wide)
        """
        from dataclasses import replace  # noqa: PLC0415

        from ..adapters._cx_freeze_compiler import CxFreezeCompiler  # noqa: PLC0415

        first = target_configs[0]
        bundle_config = replace(first, output_folder=self._config.output_folder)
        if not CxFreezeCompiler.can_build_together(target_configs):
            if any(
                t.compiler_options != first.compiler_options
                or t.optimize != first.optimize
                for t in target_configs
            ):
                raise CompilationError(
                    "cx_Freeze builds every target in one run: its options "
                    "(the cx_freeze section, optimize) must be the same for all "
                    "targets. Move them to the project's cx_freeze section."
                )
            excludes = [
                module
                for module in first.excludes
                if all(module in t.excludes for t in target_configs)
            ]
            bundle_config = replace(
                bundle_config,
                packages=_union(t.packages for t in target_configs),
                includes=_union(t.includes for t in target_configs),
                excludes=excludes,
            )
            _logger.warning(
                "cx_Freeze builds all targets together: packages/includes are "
                "merged and only the excludes shared by every target apply "
                "(%s).",
                ", ".join(excludes) or "none",
            )
        compiler_instance = self._create_compiler("Cx_Freeze", bundle_config)
        if not isinstance(compiler_instance, CxFreezeCompiler):
            raise CompilationError("Cx_Freeze factory returned an unexpected compiler")
        self._clear_output_folder()
        compiler_instance.compile_executables(target_configs)
        self._compiler_instance = compiler_instance
        return CompilationResult(
            zip_needed=True,
            compiler_name="Cx_Freeze",
            compiler_instance=compiler_instance,
        )

    # ////////////////////////////////////////////////
    # PRIVATE HELPER METHODS
    # ////////////////////////////////////////////////

    def _determine_compiler(self, compiler: _CompilerName | None) -> str:
        """
        Determine which compiler to use.

        Args:
            compiler: Explicit compiler choice or None/auto

        Returns:
            str: Compiler name to use

        Note:
            Priority: explicit choice > config.compiler > interactive prompt
        """
        # Use explicit choice if provided
        if compiler:
            return compiler

        # Use config compiler if set
        if self._config.compiler:
            return self._config.compiler

        # Interactive prompt for user choice
        return self._choose_compiler_interactively()

    def _choose_compiler_interactively(
        self, argv_flags: list[str] | None = None
    ) -> str:
        """
        Prompt user to choose a compiler interactively.

        Checks command-line flags first, then prompts if needed.

        Args:
            argv_flags: List of CLI flags to check. Defaults to sys.argv.
                Inject a custom list in tests to avoid reading global state.

        Returns:
            str: Chosen compiler name

        Raises:
            CompilationError: If selection fails
        """
        flags = argv_flags if argv_flags is not None else sys.argv
        try:
            # Check command line arguments first
            if "-cxf" in flags:
                return "Cx_Freeze"
            elif "-pyi" in flags:
                return "PyInstaller"
            elif "-nka" in flags:
                return "Nuitka"

            choices = {"1": "Cx_Freeze", "2": "PyInstaller", "3": "Nuitka"}
            selected = Prompt.ask(
                "Which compiler to use? (1: Cx_Freeze, 2: PyInstaller, 3: Nuitka)",
                choices=list(choices),
                default="1",
            )
            return choices[selected]

        except Exception as e:
            raise CompilationError(f"Failed to choose compiler: {e}") from e

    def _create_compiler(
        self, compiler_name: str, config: CompilerConfig | None = None
    ) -> CompilerPort:
        """
        Create compiler instance for the specified compiler.

        Args:
            compiler_name: Name of the compiler to create
            config: Configuration to compile (default: the service's own)

        Returns:
            CompilerPort: Compiler instance

        Raises:
            CompilationError: If compiler name is unsupported
        """
        return CompilerFactory.create_compiler(
            config=config or self._config,
            compiler_name=compiler_name,
        )

    def _zip_artifact(
        self,
        output_path: str | Path,
        progress_callback: Callable[[str, int], None] | None = None,
    ) -> None:
        """
        Create ZIP archive of the compiled output.

        Args:
            output_path: Path for the output ZIP file
            progress_callback: Optional callback(filename, progress) for progress updates

        Raises:
            ZipError: If ZIP creation fails
        """
        ZipUtils.create_zip_archive(
            source_path=self._config.output_folder,
            output_path=output_path,
            progress_callback=progress_callback,
        )

    # ////////////////////////////////////////////////
    # PROPERTIES
    # ////////////////////////////////////////////////

    @property
    def compiler_instance(self) -> CompilerPort | None:
        """
        Get the current compiler instance.

        Returns:
            CompilerPort | None: Current compiler instance or None if not compiled yet
        """
        return self._compiler_instance
